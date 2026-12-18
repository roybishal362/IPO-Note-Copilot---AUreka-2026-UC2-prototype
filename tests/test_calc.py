"""Calculation engine on a synthetic issuer whose every number can be checked by hand (see calc_fixtures)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from calc_fixtures import CR, D, demo_inputs, q

from ipo_note.calc.allotment import max_shares_below, threshold_multiple
from ipo_note.calc.core import CalcError, Q, div, round_down, whole_lots
from ipo_note.calc.engine import compute
from ipo_note.calc.inputs import CalcInputs, PeriodLabel, ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.records import Basis, MetricStatus
from ipo_note.settings import load_settings


def close(value: Decimal | None, expected, places: int = 8) -> bool:
    assert value is not None
    return abs(value - D(expected)) < D(10) ** -places


@pytest.fixture(scope="module")
def demo_profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


def run(x=None, r=None, profile=None, board="mainboard"):
    return compute(x or demo_inputs(), r or ReviewerInputs(),
                   policy=profile.policy if profile else None, bank=profile.bank if profile else None, board=board)


# ------------------------------------------------------------------------------------------- arithmetic


def test_division_rules():
    with pytest.raises(CalcError, match="division by zero"):
        div(D(1), D(0), "shares")
    with pytest.raises(CalcError, match="negative denominator"):
        div(D(1), D(-5), "net worth")
    assert div(D(-10), D(4)) == D("-2.5")  # a negative numerator is fine
    assert whole_lots(D(150), D(75)) == 2 and whole_lots(D(149), D(75)) == 1
    assert round_down(D("6.7998"), 2) == D("6.79") and round_down(D("-1.239"), 2) == D("-1.23")


def test_period_labels():
    fy = PeriodLabel.parse("FY2026")
    stub = PeriodLabel.parse("3M to 2026-06-30")
    point = PeriodLabel.parse("as at 2026-06-30")
    assert fy.fiscal_year and not fy.stub and fy.months == 12
    assert stub.stub and stub.months == 3 and not stub.fiscal_year
    assert point.months is None and not point.fiscal_year
    assert PeriodLabel.parse("FY 2024-26") is None
    assert sorted([stub, fy]) == [fy, stub]


# ------------------------------------------------------------------------------------------------ issue


def test_issue_size_market_cap_and_post_shares():
    res = run()
    assert res.value("issue.offer_shares@cap") == 6_000_000
    assert res.value("issue.post_issue_shares@cap") == 20_000_000
    assert res.value("valuation.market_cap@cap") == 400 * CR and res.value("valuation.market_cap@floor") == 380 * CR
    assert res.value("issue.size@cap") == 1_199_500_000
    assert res.value("issue.size@floor#template") == 1_140_000_000  # discount not deducted (the working's floor cell)
    assert res.value("issue.size@floor#standard") == 1_139_500_000
    assert res.metrics["issue.size@floor#template"].basis is Basis.TEMPLATE
    assert res.value("issue.category_amount.total@cap") == res.value("issue.size@cap")


def test_full_book_template_vs_actual_anchor():
    res = run()
    assert res.value("issue.full_book@cap#template") == res.value("issue.full_book@cap#standard") == 833_000_000
    # The anchor book was not filled to 60% of the QIB portion: the working's assumption now differs from the facts.
    smaller_anchor = demo_inputs(anchor_shares=q(1_700_000, "anchor"), qib_net_shares=q(1_275_000, "QIB net"))
    res = run(smaller_anchor)
    assert res.value("issue.full_book@cap#template") == 833_000_000
    assert res.value("issue.full_book@cap#standard") == 833_000_000 + 85_000 * 200


def test_maximum_bid_rebuilt_and_checked_against_the_exchange():
    res = run()
    assert res.value("allotment.max_bid_shares#standard") == 4_164_975  # 55,533 whole lots of 75
    assert res.value("allotment.max_bid_shares#template") == 4_164_975
    assert res.checks["allotment.max_bid_matches_exchange"].passed is True
    wrong = run(demo_inputs(max_bid_qty_qib=q(4_165_000, "max QIB bid")))
    check = wrong.checks["allotment.max_bid_matches_exchange"]
    assert check.passed is False and check.difference == 25


def test_fresh_issue_stated_as_an_amount_is_price_dependent():
    x = demo_inputs(fresh_shares=q(None, "fresh issue shares"), fresh_amount=q(50 * CR, "fresh issue amount"),
                    post_issue_shares_stated=q(None, "post-issue shares stated"))
    res = run(x)
    assert res.value("issue.fresh_shares@cap") == 2_500_000
    assert res.value("issue.fresh_shares@floor") == 2_631_578  # rounded down to whole shares
    assert res.value("issue.post_issue_shares@floor") == 20_631_578
    assert res.value("valuation.market_cap@cap") == 20_500_000 * 200
    assert res.value("issue.fresh_amount@cap") == 50 * CR
    assert res.checks["issue.post_shares_match_offer_document"].passed is None  # placeholder in the RHP: unresolved


def test_categories_that_do_not_add_up_are_flagged():
    res = run(demo_inputs(retail_shares=q(2_082_000, "retail")))
    check = res.checks["issue.categories_add_up"]
    assert check.passed is False and check.difference == -500 and check.severity == "critical"


# --------------------------------------------------------------------------------------------- valuation


def test_eps_and_pe_on_both_bases():
    res = run()
    # The working divides the annualised PAT by PRE-issue shares: 40 crore / 1.8 crore shares.
    assert close(res.value("valuation.eps#template"), D(400_000_000) / D(18_000_000))
    assert close(res.value("valuation.pe@cap#template"), 9) and close(res.value("valuation.pe@floor#template"), "8.55")
    assert res.value("valuation.pe@cap#standard") == 10 and res.value("valuation.pe@floor#standard") == D("9.5")
    assert res.value("valuation.pe_post_issue@cap") == 10


def test_pe_on_a_loss_is_not_meaningful():
    x = demo_inputs()
    periodic = dict(x.periodic)
    periodic["rhp.eps_diluted"] = {"FY2026": q("-3.20")}
    periodic["rhp.pat"] = {"FY2026": q(-5 * CR)}
    res = run(replace(x, periodic=periodic))
    for metric in ("valuation.pe@cap#standard", "valuation.pe@cap#template", "valuation.pe_post_issue@cap"):
        record = res.metrics[metric]
        assert record.status is MetricStatus.NOT_MEANINGFUL and record.value is None, metric
        assert "loss" in record.note
    assert res.value("fin.profitable_years") == 0


def test_price_to_book_three_ways():
    res = run()
    assert close(res.value("valuation.pb@cap#template"), D(4_000_000_000) / D(3_399_500_000))
    assert close(res.value("valuation.pb_fresh_only@cap#template"), D(4_000_000_000) / D(2_600_000_000))
    assert res.value("valuation.pb@cap#standard") == 2 and res.value("valuation.pb@floor#standard") == D("1.9")
    reviewer = ReviewerInputs(template_net_worth=D(200 * CR), template_net_worth_source="reviewer note")
    res = run(r=reviewer)
    pb = res.metrics["valuation.pb@cap#template"]
    assert any(i.ref == "reviewer.template_net_worth" for i in pb.inputs)


def test_zero_nav_is_invalid_not_a_number():
    x = demo_inputs()
    periodic = dict(x.periodic)
    periodic["rhp.nav_per_share"] = {"FY2026": q(0)}
    res = run(replace(x, periodic=periodic))
    record = res.metrics["valuation.pb@cap#standard"]
    assert record.status is MetricStatus.INVALID and "division by zero" in record.note


def test_peer_statistics_exclude_the_issuer_and_peers_without_a_pe():
    res = run()
    assert res.value("valuation.peer_pe.highest") == 30 and res.value("valuation.peer_pe.lowest") == 10
    assert res.value("valuation.peer_pe.average") == 20 and res.value("valuation.peer_pe.median") == 20
    assert res.value("valuation.peer_count") == 3
    assert "Peer D Limited" in res.metrics["valuation.peer_pe.median"].note
    assert res.value("valuation.premium_to_peer_median@cap") == -50
    assert all(res.checks[f"valuation.industry_pe_{k}_matches_peers"].passed for k in ("highest", "lowest", "average"))


def test_missing_price_leaves_metrics_not_computed_with_the_reason():
    res = run(demo_inputs(price_cap=q(None, "price band cap")))
    record = res.metrics["valuation.market_cap@cap"]
    assert record.status is MetricStatus.NOT_COMPUTED and record.value is None
    assert "price band cap" in record.note
    assert res.metrics["valuation.pe@cap#standard"].status is MetricStatus.NOT_COMPUTED
    assert res.value("valuation.market_cap@floor") == 380 * CR  # the other end still works


# -------------------------------------------------------------------------------------------- financials


def test_margins_growth_and_cagr():
    res = run()
    assert res.value("fin.ebitda_margin@FY2026") == 24
    assert res.value("fin.pat_margin@FY2026") == 16
    assert close(res.value("fin.pat_margin_on_total_income@FY2026"), D(4000) / D(260))
    assert close(res.value("fin.revenue_growth@FY2025"), D(100) / D(3))
    assert res.value("fin.revenue_growth@FY2026") == 25
    assert close(res.value("fin.revenue_cagr@FY2024-FY2026"), (D(250) / D(150)).sqrt() * 100 - 100)
    # the stub period gets a margin but is never compared with a year
    assert "not annualised" in res.metrics["fin.pat_margin@3M to 2026-06-30"].note
    assert not any(k.startswith("fin.revenue_growth@3M") for k in res.metrics)


def test_ronw_closing_and_average_and_the_stated_basis():
    res = run()
    assert close(res.value("fin.ronw_closing@FY2026"), D(4000) / D(180))
    assert res.value("fin.ronw_average@FY2026") == 25
    check = res.checks["rhp.ronw_matches_statements@FY2026"]
    assert check.passed is True and "average net worth" in check.note
    margin = res.checks["rhp.pat_margin_matches_statements@FY2026"]
    assert margin.passed is True and "total income" in margin.note  # 15.38 is PAT ÷ total income


def test_negative_cagr_base_is_invalid():
    x = demo_inputs()
    periodic = dict(x.periodic)
    periodic["rhp.pat"] = {"FY2024": q(-1 * CR), "FY2025": q(2 * CR), "FY2026": q(3 * CR)}
    res = run(replace(x, periodic=periodic))
    assert res.metrics["fin.pat_cagr@FY2024-FY2026"].status is MetricStatus.INVALID
    assert res.value("fin.profitable_years") == 2


# ---------------------------------------------------------------------------- leverage, cash and identities


def dash(name: str) -> Q:
    """A statement line printed as a dash: not applicable in the source, which a sum reads as nil."""
    return Q(None, f"test.{name.replace(' ', '_')}", name, "rupee", note="is printed as not applicable in the source")


def statements(x: CalcInputs | None = None, **series) -> CalcInputs:
    x = x or demo_inputs()
    return replace(x, periodic={**x.periodic, **{f"rhp.{field}": values for field, values in series.items()}})


# Demo Optics FY2026: revenue 250, EBITDA 60, PAT 40, net worth 180 (Rs crore); FY2025 net worth 140.
LEVERAGE = dict(
    borrowings_long_term={"FY2025": dash("long-term borrowings FY2025"), "FY2026": q(30 * CR)},
    borrowings_short_term={"FY2025": q(20 * CR), "FY2026": q(24 * CR)},
    cash_and_bank={"FY2025": q(6 * CR), "FY2026": q(10 * CR)},
    other_bank_balances={"FY2025": dash("other bank balances FY2025"), "FY2026": q(4 * CR)},
    finance_costs={"FY2026": q(5 * CR)},
    pbt={"FY2026": q(52 * CR)},
    cfo={"FY2025": q(15 * CR), "FY2026": q(-8 * CR), "3M to 2026-06-30": q(1 * CR)},
    inventories={"FY2026": q(50 * CR), "3M to 2026-06-30": q(55 * CR)},
    trade_receivables={"FY2026": q(75 * CR)},
    contingent_liabilities={"FY2026": q(27 * CR)},
)


def test_borrowings_net_debt_and_gearing_read_a_dash_as_nil():
    res = run(statements(**LEVERAGE))
    assert res.value("fin.total_borrowings@FY2026") == 54 * CR
    assert res.value("fin.total_borrowings@FY2025") == 20 * CR  # the dash for long-term borrowings is nil
    assert res.metrics["fin.total_borrowings@FY2025"].inputs[0].value == 0
    assert "a dash is nil" in res.metrics["fin.total_borrowings@FY2025"].formula
    assert res.value("fin.net_debt@FY2026") == 40 * CR  # 54 - cash 10 - other bank balances 4
    assert res.value("fin.net_debt@FY2025") == 14 * CR
    assert res.value("fin.debt_to_equity@FY2026") == D("0.3")
    assert close(res.value("fin.debt_to_equity@FY2025"), D(20) / D(140))


def test_a_missing_statement_row_is_not_nil():
    series = dict(LEVERAGE, other_bank_balances={"FY2025": dash("other bank balances FY2025")})  # no FY2026 row
    res = run(statements(**series))
    debt = res.metrics["fin.net_debt@FY2026"]
    assert debt.value is None and debt.status is MetricStatus.NOT_COMPUTED and "row not found" in debt.note
    assert res.value("fin.total_borrowings@FY2026") == 54 * CR  # what does not need the row is still computed


def test_interest_cover_cash_conversion_and_working_capital_days():
    res = run(statements(**LEVERAGE))
    assert res.value("fin.interest_coverage@FY2026") == 12  # EBITDA 60 / finance costs 5
    assert close(res.value("fin.ebit_interest_coverage@FY2026"), D(57) / D(5))  # (PBT 52 + 5) / 5
    assert res.value("fin.cfo_to_pat@FY2026") == D("-0.2")  # cash went out in a profitable year
    assert res.value("fin.cfo_to_pat@FY2025") == D("0.5")
    assert close(res.value("fin.cfo_to_ebitda@FY2026"), D(-8) / D(60))
    assert "fin.cfo_to_pat@3M to 2026-06-30" not in res.metrics  # a loss period: the ratio's sign would mislead
    assert res.value("fin.inventory_days@FY2026") == 73  # 50 / 250 x 365
    assert close(res.value("fin.receivable_days@FY2026"), D("109.5"))
    assert not any(k.startswith("fin.inventory_days@3M") for k in res.metrics)  # a stub's revenue understates
    assert res.value("fin.contingent_to_net_worth@FY2026") == 15  # 27 / 180


def test_enterprise_value_at_the_cap():
    res = run(statements(**LEVERAGE))
    # market cap 400 + the latest net debt 40 - the fresh issue's cash at the cap 40 (Rs crore)
    assert res.value("valuation.ev@cap") == 400 * CR
    assert close(res.value("valuation.ev_ebitda@cap"), D(400) / D(60))
    assert "net debt (FY2026)" in res.metrics["valuation.ev@cap"].formula
    assert "EBITDA (FY2026)" in res.metrics["valuation.ev_ebitda@cap"].formula


def test_enterprise_value_of_an_offer_for_sale_alone():
    res = run(statements(demo_inputs(fresh_shares=q(0, "fresh issue shares")), **LEVERAGE))
    assert res.value("valuation.ev@cap") == res.value("valuation.market_cap@cap") + 40 * CR  # no cash comes in


def test_no_enterprise_value_without_a_balance_sheet():
    assert "valuation.ev@cap" not in run().metrics


BALANCED = dict(
    total_assets={"FY2026": q(300 * CR)}, total_liabilities={"FY2026": q(120 * CR)},  # net worth 180
    cfo={"FY2026": q(-8 * CR)}, cfi={"FY2026": q(-3 * CR)}, cff={"FY2026": q(12 * CR)},
    net_change_in_cash={"FY2026": q(1 * CR)}, cash_opening={"FY2026": q(9 * CR)}, cash_closing={"FY2026": q(10 * CR)},
)
IDENTITIES = ("fin.balance_sheet_balances@FY2026", "fin.cash_flows_add_up@FY2026", "fin.cash_reconciles@FY2026")


def test_statement_identities_hold():
    res = run(statements(**BALANCED))
    assert [res.checks[check].passed for check in IDENTITIES] == [True, True, True]


@pytest.mark.parametrize(("field", "misread", "check"), [
    ("total_assets", 310 * CR, "fin.balance_sheet_balances@FY2026"),
    ("cff", 21 * CR, "fin.cash_flows_add_up@FY2026"),
    ("cash_closing", 19 * CR, "fin.cash_reconciles@FY2026"),
])
def test_a_misread_row_breaks_its_identity(field, misread, check):
    res = run(statements(**dict(BALANCED, **{field: {"FY2026": q(misread)}})))
    failed = res.checks[check]
    assert failed.passed is False and failed.severity == "major" and "misread" in failed.note
    assert failed.unit == "rupee"


def test_identity_tolerance_follows_the_printed_precision():
    # Rs crore to two decimals: each figure may be off by Rs 50,000, so four figures may miss by Rs 2 lakh
    crore = dict(cfo={"FY2026": q(-80_100_000)}, cfi={"FY2026": q(-30_200_000)}, cff={"FY2026": q(120_400_000)},
                 net_change_in_cash={"FY2026": q(10_300_000)})
    agrees = run(statements(**crore)).checks["fin.cash_flows_add_up@FY2026"]
    assert agrees.passed is True and agrees.tolerance == 200_000
    # the same Rs 2 lakh gap between figures printed in Rs million to two decimals is beyond rounding
    million = dict(cfo={"FY2026": q(-80_110_000)}, cfi={"FY2026": q(-30_220_000)}, cff={"FY2026": q(120_430_000)},
                   net_change_in_cash={"FY2026": q(10_300_000)})
    differs = run(statements(**million)).checks["fin.cash_flows_add_up@FY2026"]
    assert differs.passed is False and differs.tolerance == 100_000


# ---------------------------------------------------------------------------------------------- holding


def test_promoter_public_and_free_float_readings():
    res = run()
    assert res.value("holding.promoter_pre_pct") == 55
    assert res.value("holding.promoter_post_pct@cap") == D("40.5")
    assert res.value("holding.public_post_pct@cap#standard") == D("59.5")
    assert res.value("holding.free_float_tradable@cap#standard") == D("21.075")
    assert close(res.value("holding.free_float#template"), D(100) / D(3))
    assert res.value("holding.promoter_dilution_pct@cap") == D("14.5")


# -------------------------------------------------------------------------------------------- allotment


def test_application_is_made_lot_exact():
    res = run(r=ReviewerInputs(application_amount=D(10 * CR)))
    assert res.value("allotment.application_shares#template") == 500_000
    assert res.value("allotment.application_shares#standard") == 499_950  # 6,666 lots of 75
    assert res.value("allotment.unallotable_remainder") == 50
    assert res.value("allotment.application_amount#standard") == 99_990_000


def test_bid_price_outside_the_band_is_refused():
    res = run(r=ReviewerInputs(application_amount=D(10 * CR), bid_price=D(205)))
    record = res.metrics["allotment.application_shares#template"]
    assert record.status is MetricStatus.NOT_COMPUTED and "outside the price band" in record.note


def test_scenarios_follow_the_working_and_the_standard_basis():
    res = run(r=ReviewerInputs(application_amount=D(10 * CR)))
    assert res.value("allotment.amount@25x#template") == 4_000_000
    assert res.value("allotment.shares@25x#template") == 20_000
    assert res.value("allotment.shares_whole_lots@25x#template") == 19_950
    assert res.value("allotment.face_value_lakh@25x#template") == D("1.99")  # ROUNDDOWN(1.995, 2)
    assert res.value("allotment.shares@25x#standard") == 19_950
    # undersubscribed: the whole application is allotted, never more
    assert res.value("allotment.shares@10x#standard") == 49_950


def test_threshold_formula_against_brute_force():
    application, lot = D(8_499_981), D(21)
    allowed = max_shares_below(D(572_821), strict=True)
    assert allowed == 572_820
    s_star = threshold_multiple(application, allowed, lot)
    allotted = lambda s: whole_lots(application / s, lot) * lot  # noqa: E731
    assert allotted(s_star + D("0.000001")) <= allowed
    assert allotted(s_star) > allowed  # exclusive boundary
    assert allotted(s_star - D("0.0001")) > allowed
    assert threshold_multiple(D(1000), D(5000), lot) == 0  # met even if fully allotted
    assert max_shares_below(D("572821.4"), strict=True) == 572_821
    assert max_shares_below(D(572_821), strict=False) == 572_821


def test_thresholds_use_the_policy_and_existing_holdings(demo_profile):
    r = ReviewerInputs(application_amount=D(10 * CR), issuer_industry="Aerospace and defence")
    res = run(r=r, profile=demo_profile)
    holding = res.metrics["allotment.threshold.holding"]  # demo policy: below 2%
    assert close(holding.value, D(499_950) / D(5_334 * 75))
    assert "at least 1.25x" in holding.note
    assert res.value("allotment.threshold.sast_disclosure") == 0
    assert res.value("allotment.threshold.allotment_cap#alone") == 0
    # existing aerospace holdings (32.50 + 11.00 crore) already exceed the 40 crore cap: never met
    capped = res.metrics["allotment.threshold.allotment_cap#with_existing"]
    assert capped.status is MetricStatus.NOT_MEANINGFUL and "already used up" in capped.note
    held = run(r=replace(r, existing_issuer_shares=D(390_000)), profile=demo_profile)
    assert held.value("allotment.threshold.holding") > holding.value


# ------------------------------------------------------------------------------------------------ limits


def test_limits_headroom_and_the_binding_constraint(demo_profile):
    res = run(r=ReviewerInputs(application_amount=D(10 * CR)), profile=demo_profile)
    assert res.value("limits.L-INT-TOTAL.limit") == 1500 * CR
    assert res.value("limits.L-INT-TOTAL.headroom_before") == 260 * CR
    assert res.value("limits.L-INT-TOTAL.headroom_after") == 260 * CR - 99_990_000
    assert res.value("limits.L-INT-TOTAL.headroom_after#template") == 250 * CR
    assert res.value("limits.L-REG-S19-2.limit") == 60_000_000  # 30% of the investee's 20 crore paid-up capital
    assert res.metrics["limits.L-CR-SINGLE.utilisation_after"].status is MetricStatus.NOT_COMPUTED
    assert res.value("limits.max_application_shares") == 4_164_975
    assert "maximum QIB bid" in res.metrics["limits.max_application_shares"].note
    assert res.checks["limits.direct_within_all_forms"].passed is True

    def with_exposure(**changes):
        exposure = demo_profile.bank.exposure.model_copy(update={k: D(v) * CR for k, v in changes.items()})
        bank = demo_profile.bank.model_copy(update={"exposure": exposure})
        return compute(demo_inputs(), ReviewerInputs(application_amount=D(10 * CR)), policy=demo_profile.policy,
                       bank=bank, board="mainboard")

    res = with_exposure(mainboard_ipo_outstanding=1490, capital_market_all_forms=1000)
    assert res.value("limits.max_application_shares") == 499_950  # 10 crore headroom in whole lots
    assert "all equity IPO investments" in res.metrics["limits.max_application_shares"].note
    assert res.checks["limits.direct_within_all_forms"].passed is False  # direct above all forms: a basis conflict

    res = with_exposure(direct_capital_market=5000)  # already above the 20% regulatory limit
    assert res.value("limits.L-REG-DIRECT.headroom_before") < 0
    assert res.value("limits.max_application_shares") == 0


def test_no_bank_parameters_means_no_limits():
    res = run(r=ReviewerInputs(application_amount=D(10 * CR)))
    assert not any(k.startswith("limits.") for k in res.metrics)
    assert res.notes and "bank parameters" in res.notes[0]


# ------------------------------------------------------------------------------------------------ market


def test_stop_loss_gmp_and_bid_economics(demo_profile):
    r = ReviewerInputs(application_amount=D(10 * CR), gmp=D(50), gmp_source="snapshot 2026-10-14 10:00 IST",
                       treps_rate_pct=D("6.5"), fd_rate_pct=D("6.0"), days_blocked=D(3))
    res = run(r=r, profile=demo_profile)
    assert res.value("market.stop_loss_amount") == 14  # demo policy: 7% of 200
    assert res.value("market.stop_loss_trigger") == 186
    assert res.value("market.gmp_pct") == 25 and res.value("market.expected_listing_price") == 250
    amount = D(99_990_000)
    carry = amount * D(95) / 100 * D("0.5") / 100 * 3 / D(365)
    current = amount * D(5) / 100 * D("6.5") / 100 * 3 / D(365)
    assert close(res.value("economics.funding_cost"), carry + current)
    assert res.value("economics.listing_gain@25x") == 19_950 * 50
    assert "assumed input" in res.metrics["economics.deposit_carry_cost"].note  # the 95% placement default
    assert "unregulated" in res.metrics["economics.net_gain@25x"].note


def test_economics_wait_for_the_reviewer():
    res = run(r=ReviewerInputs(application_amount=D(10 * CR)))
    record = res.metrics["economics.funding_cost"]
    assert record.status is MetricStatus.NOT_COMPUTED
    assert res.metrics["market.gmp_pct"].status is MetricStatus.NOT_COMPUTED


# ------------------------------------------------------------------------------------------ reproducible


def test_same_inputs_same_fingerprint_and_any_change_shows(demo_profile):
    r = ReviewerInputs(application_amount=D(10 * CR))
    first, second = run(r=r, profile=demo_profile), run(r=r, profile=demo_profile)
    assert first.fingerprint == second.fingerprint
    changed = run(demo_inputs(price_cap=q(201, "price band cap")), r=r, profile=demo_profile)
    assert changed.fingerprint != first.fingerprint


def test_every_metric_has_a_formula_and_lineage(demo_profile):
    res = run(r=ReviewerInputs(application_amount=D(10 * CR), gmp=D(50)), profile=demo_profile)
    for metric_id, record in res.metrics.items():
        assert record.formula, metric_id
        assert record.inputs, metric_id
        assert all(i.ref for i in record.inputs), metric_id
        if record.status is not MetricStatus.OK:
            assert record.note, metric_id  # every gap says why
