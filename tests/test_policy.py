"""Policy engine on the synthetic Demo Optics issue and the demo profile (no bank values).

Demo Optics: band 190-200, 18,000,000 shares before and 20,000,000 after the offer (fresh 2,000,000, offer for
sale 4,000,000), anchor 1,785,000, QIB net 1,190,000, lot 75, face value 10. A Rs 10 crore application at the
cap is 499,950 shares in whole lots.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from calc_fixtures import CR, demo_inputs, q

from ipo_note.calc.engine import compute
from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.config.models import (
    AllotmentCapTest,
    FreeFloatTest,
    MetricMinTest,
    ProfitYearsTest,
    TrackRecordTest,
)
from ipo_note.policy.engine import (
    PolicyContext,
    PolicyError,
    evaluate_policy,
    indian,
    policy_gate,
    readings_to_adopt,
)
from ipo_note.records import (
    IST,
    BuildClass,
    ComplianceStatus as S,
    DocType,
    ExtractedFieldRecord,
    ExtractionMethod,
    PolicyConfirmation,
    ReviewerDecision,
)
from ipo_note.settings import load_settings
from ipo_note.verify.facts import DocumentFields, FactSet

D = Decimal
AS_OF = date(2026, 10, 15)
TEN_CRORE = ReviewerInputs(application_amount=10 * CR)


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


def rec(field_id: str, value, *, row: str | None = None) -> ExtractedFieldRecord:
    return ExtractedFieldRecord(field_id=field_id, name=field_id, value=value, method=ExtractionMethod.TEXT,
                                evidence_confidence=0.95, build_class=BuildClass.PUBLIC, row_label=row)


def demo_facts(*, rating: str | None = "CARE A; Stable", rated_company: str = "Demo Optics Limited",
               rated_on: date = date(2026, 8, 1), incorporated: date = date(2020, 1, 15),
               listing: str = "BSE, NSE", directors: tuple[str, ...] = ("Asha Rao",), extra=()) -> FactSet:
    rhp = [("rhp.incorporation_date", rec("rhp.incorporation_date", incorporated)),
           ("rhp.listing_exchanges", rec("rhp.listing_exchanges", listing)),
           ("rhp.in_principle_approval_date", rec("rhp.in_principle_approval_date", date(2026, 9, 1))),
           ("rhp.litigation_summary", rec("rhp.litigation_summary", "Against the company: 2 tax proceedings")),
           ("rhp.wilful_defaulter", rec("rhp.wilful_defaulter", False)),
           ("rhp.promoters", rec("rhp.promoters", "Ravi Menon; Demo Holdings Private Limited"))]
    rhp += [(f"rhp.directors#{d}", rec("rhp.directors", "Director", row=d)) for d in directors]
    rhp += list(extra)
    docs = [DocumentFields("RHP-1", DocType.RHP, dict(rhp))]
    if rating is not None:
        docs.append(DocumentFields("RATING-1", DocType.RATING_RATIONALE, {
            "rating.long_term_bank_facilities#CARE": rec("rating.long_term_bank_facilities", rating, row="CARE"),
            "rating.date#CARE": rec("rating.date", rated_on, row="CARE"),
            "rating.company#CARE": rec("rating.company", rated_company, row="CARE"),
        }))
    return FactSet(docs)


def evaluate(profile, *, x=None, r=TEN_CRORE, facts=None, policy=None, bank=None, ctx=None, board="mainboard"):
    x = x or demo_inputs()
    policy = policy or profile.policy
    bank = bank or profile.bank
    calc = compute(x, r, policy=policy, bank=bank, board=board)
    return evaluate_policy(policy, board, calc, x, r, demo_facts() if facts is None else facts, bank,
                           ctx or PolicyContext(as_of=AS_OF, bank_params_age_days=15))


def with_test(policy, test, board="mainboard"):
    tests = tuple(test if t.id == test.id else t for t in policy.tests_for(board))
    return policy.model_copy(update={"boards": {**policy.boards, board: tests}})


def adopting(readings: dict[str, str] | None = None, **kw) -> PolicyContext:
    """Gate G0 confirmed by a reviewer, with the bank's reading adopted for each named rule."""
    confirmation = PolicyConfirmation(version="DEMO-2026.1", source_sha256="a" * 64, confirmed_by="Checker",
                                      confirmed_at=datetime(2026, 10, 14, 10, 0, tzinfo=IST), readings=readings or {})
    return PolicyContext(as_of=AS_OF, bank_params_age_days=15, confirmation=confirmation, **kw)


BANK_FACILITIES = {"MB-RATING": "bank_facilities"}


# ------------------------------------------------------------------------------------------- overall


def test_demo_issue_is_reported_rule_by_rule(profile):
    res = evaluate(profile)
    ids = [t.test_id for t in res.tests]
    assert ids[0] == "MB-RATING" and "MB-LIMITS:L-INT-SINGLE" in ids and "MB-LIMITS:L-CR-GROUP" in ids
    assert any(t.test_id.startswith("NOT-SPECIFIED:") for t in res.tests)
    assert res.get("MB-MCAP").status is S.BREACHED  # 380-400 crore against a 1,500 crore minimum
    assert res.summary.outcome == "not_eligible_as_proposed"
    assert "MB-MCAP" in res.summary.deviations
    assert "Chief Financial Officer" in res.summary.headline  # who may approve with deviations
    assert res.summary.approval.startswith("IPO committee (synthetic demo) recommends")
    for t in res.tests:  # every conclusion carries its evidence or its reason
        assert t.evidence or t.note or t.status in (S.NOT_SPECIFIED,)


def test_breach_dominates_manual_review_and_conditions(profile):
    res = evaluate(profile)
    statuses = {t.status for t in res.tests}
    assert {S.BREACHED, S.MANUAL_REVIEW, S.CONDITIONAL} <= statuses
    assert res.summary.outcome == "not_eligible_as_proposed"


# ------------------------------------------------------------------------------------------- gate G0


def test_unversioned_policy_blocks_every_conclusion_but_keeps_the_provisional_view(profile):
    meta = profile.policy.policy.model_copy(update={"version": None, "effective_date": None})
    policy = profile.policy.model_copy(update={"policy": meta})
    res = evaluate(profile, policy=policy)
    assert {t.status for t in res.tests} == {S.BLOCKED, S.NOT_SPECIFIED}
    assert res.get("MB-MCAP").computed is S.BREACHED and res.get("MB-MCAP").blocked_reason
    assert res.summary.outcome == "blocked" and res.summary.provisional_outcome == "not_eligible_as_proposed"
    assert "MB-MCAP" in res.summary.deviations  # the provisional picture is still complete
    assert res.summary.counts["blocked"] == len(res.tests) - res.summary.counts["not_specified"]


def test_confirmation_unblocks_only_for_the_same_file_and_an_effective_version(profile):
    sha = "a" * 64
    meta = profile.policy.policy.model_copy(update={"version": None, "effective_date": None, "source_sha256": sha})
    policy = profile.policy.model_copy(update={"policy": meta})

    def ctx(file_sha: str, effective: date | None = None) -> PolicyContext:
        return PolicyContext(as_of=AS_OF, confirmation=PolicyConfirmation(
            version="IP-2026-v4", effective_date=effective, source_sha256=file_sha, confirmed_by="Checker",
            confirmed_at=datetime(2026, 10, 14, 10, 0, tzinfo=IST)))

    assert policy_gate(policy, ctx(sha)) is None
    assert "not the one the rules were transcribed from" in policy_gate(policy, ctx("b" * 64))
    assert "takes effect on 2026-11-01" in policy_gate(policy, ctx(sha, date(2026, 11, 1)))


# ------------------------------------------------------------------------------------------- rating


def test_rating_depends_on_which_rating_until_the_bank_adopts_one(profile):
    t = evaluate(profile).get("MB-RATING")
    assert t.status is S.MANUAL_REVIEW and t.sensitive  # the bank facilities pass; no issuer rating exists
    assert t.note.startswith("depends on which rating the policy means")
    assert [(r.definition, r.status) for r in t.readings] == [("bank_facilities", S.COMPLIANT),
                                                              ("issuer", S.MANUAL_REVIEW)]
    assert not any(r.primary for r in t.readings)  # no reading sets the status yet
    adopted = evaluate(profile, ctx=adopting(BANK_FACILITIES)).get("MB-RATING")
    assert adopted.status is S.COMPLIANT and adopted.computed is S.COMPLIANT and adopted.sensitive
    assert [r.primary for r in adopted.readings] == [True, False]
    assert "adopted at gate G0" in adopted.note and "read as 'issuer rating" in adopted.note
    assert "rating.date#CARE" in adopted.evidence


@pytest.mark.parametrize("facts, expected, words", [
    (dict(rating="CARE BBB; Stable"), S.BREACHED, "below the minimum"),
    (dict(rated_company="Demo Optronics Limited"), S.MANUAL_REVIEW, "rates Demo Optronics Limited"),
    (dict(rated_on=date(2025, 6, 30)), S.MANUAL_REVIEW, "more than 365 days"),
    (dict(rating=None), S.MANUAL_REVIEW, "no rating of this kind"),
])
def test_rating_edge_cases(profile, facts, expected, words):
    t = evaluate(profile, facts=demo_facts(**facts), ctx=adopting(BANK_FACILITIES)).get("MB-RATING")
    assert t.status is expected and words in t.note


def test_undecided_rating_still_shows_why_each_reading_fails(profile):
    res = evaluate(profile, facts=demo_facts(rating="CARE BBB; Stable"))
    t = res.get("MB-RATING")
    assert t.status is S.MANUAL_REVIEW and "breached if read as" in t.note and "below the minimum" in t.note
    assert "MB-RATING" not in res.summary.deviations  # not a deviation until the reading is settled


def test_company_suffixes_do_not_count_as_a_different_company(profile):
    facts = demo_facts(rated_company="DEMO OPTICS LTD")
    assert evaluate(profile, facts=facts, ctx=adopting(BANK_FACILITIES)).get("MB-RATING").status is S.COMPLIANT


# ------------------------------------------------------------------------------------------- market cap


def test_market_cap_between_floor_and_cap_is_conditional_on_the_final_price(profile):
    rule = MetricMinTest(id="MB-MCAP", kind="metric_min", title="Post-issue market capitalisation",
                         metric="post_issue_market_cap", min_value=D(390), clause="At least Rs 390 crore.")
    t = evaluate(profile, policy=with_test(profile.policy, rule)).get("MB-MCAP")
    assert t.status is S.CONDITIONAL
    assert t.condition == "the final issue price is at least ₹195.00"  # 390 crore ÷ 20,000,000 shares
    assert [r.status for r in t.readings] == [S.BREACHED, S.COMPLIANT]
    assert t.borderline  # within 5% of the minimum at both ends


def test_market_cap_exactly_at_the_minimum_is_compliant(profile):
    rule = MetricMinTest(id="MB-MCAP", kind="metric_min", title="Post-issue market capitalisation",
                         metric="post_issue_market_cap", min_value=D(380), clause="At least Rs 380 crore.")
    assert evaluate(profile, policy=with_test(profile.policy, rule)).get("MB-MCAP").status is S.COMPLIANT


# ------------------------------------------------------------------------------------------- profit


def _pat(**years):
    x = demo_inputs()
    periodic = dict(x.periodic)
    periodic["rhp.pat"] = {k: q(v * CR if v is not None else None) for k, v in years.items()}
    return demo_inputs(periodic=periodic)


def test_profit_and_stub_loss_note(profile):
    t = evaluate(profile).get("MB-PROFIT")
    assert t.status is S.COMPLIANT and "stub period (3M to 2026-06-30) shows a loss of ₹2.00 crore" in t.note


@pytest.mark.parametrize("tech_led, expected", [(None, S.MANUAL_REVIEW), (True, S.COMPLIANT), (False, S.BREACHED)])
def test_loss_in_the_third_year_depends_on_the_tech_led_call(profile, tech_led, expected):
    x = _pat(FY2024=-5, FY2025=30, FY2026=40)
    r = ReviewerInputs(application_amount=10 * CR, tech_led=tech_led)
    t = evaluate(profile, x=x, r=r).get("MB-PROFIT")
    assert t.status is expected
    if tech_led is None:
        assert "technology-led" in t.note


def test_profit_needs_every_year(profile):
    assert evaluate(profile, x=_pat(FY2025=30, FY2026=40)).get("MB-PROFIT").status is S.MANUAL_REVIEW
    assert evaluate(profile, x=_pat(FY2024=20, FY2025=None, FY2026=40)).get("MB-PROFIT").status is S.MANUAL_REVIEW
    assert evaluate(profile, x=_pat(FY2024=20, FY2025=0, FY2026=40)).get("MB-PROFIT").status is S.BREACHED  # zero is not a profit
    assert evaluate(profile, x=_pat(FY2023=20, FY2024=20, FY2026=40)).get("MB-PROFIT").status is S.MANUAL_REVIEW


def test_profit_rule_without_a_tech_led_exception(profile):
    rule = ProfitYearsTest(id="MB-PROFIT", kind="profit_years", title="Profit", years=3, clause="Three years.")
    t = evaluate(profile, x=_pat(FY2024=-5, FY2025=30, FY2026=40), policy=with_test(profile.policy, rule))
    assert t.get("MB-PROFIT").status is S.BREACHED


# ------------------------------------------------------------------------------------------- free float


def test_free_float_readings_and_sensitivity(profile):
    t = evaluate(profile).get("MB-FLOAT")
    assert t.status is S.COMPLIANT and not t.sensitive and t.readings[0].primary  # every reading clears 10%
    values = {r.definition: r.value for r in t.readings}
    assert values["template"].quantize(D("0.01")) == D("33.33")  # 6,000,000 ÷ 18,000,000
    assert values["offer_post"] == D(30)  # 6,000,000 ÷ 20,000,000
    assert values["tradable"] == D("21.075")  # (6,000,000 − 1,785,000) ÷ 20,000,000
    assert values["public_holding"] == D("59.5")  # 100 − 8,100,000 ÷ 20,000,000
    rule = FreeFloatTest(id="MB-FLOAT", kind="free_float_min", title="Free float", min_pct=D(25), clause="25%.")
    policy = with_test(profile.policy, rule)
    strict = evaluate(profile, policy=policy).get("MB-FLOAT")
    assert strict.status is S.MANUAL_REVIEW and strict.sensitive  # the working passes, the policy's words do not
    assert strict.note.startswith("depends on how free float is measured") and "(the IC note's label)" in strict.note
    adopted = evaluate(profile, policy=policy, ctx=adopting({"MB-FLOAT": "template"})).get("MB-FLOAT")
    assert adopted.status is S.COMPLIANT and adopted.sensitive
    assert "read as 'shares not locked in at listing" in adopted.note and "it would be breached" in adopted.note
    words = evaluate(profile, policy=policy, ctx=adopting({"MB-FLOAT": "tradable"}))
    assert words.get("MB-FLOAT").status is S.BREACHED and "MB-FLOAT" in words.summary.deviations


def test_agreeing_readings_still_flag_a_borderline_one(profile):
    rule = FreeFloatTest(id="MB-FLOAT", kind="free_float_min", title="Free float", min_pct=D(21), clause="21%.")
    t = evaluate(profile, policy=with_test(profile.policy, rule)).get("MB-FLOAT")
    assert t.status is S.COMPLIANT and not t.sensitive and t.borderline  # 21.08% is within 5% of 21%
    adopted = evaluate(profile, policy=with_test(profile.policy, rule.model_copy(update={"min_pct": D(25)})),
                       ctx=adopting({"MB-FLOAT": "template"})).get("MB-FLOAT")
    assert not adopted.borderline  # 33.33% on the adopted reading is far from 25%


# ------------------------------------------------------------------------------------------- holding


def test_holding_small_application_meets_the_rule_at_any_subscription(profile):
    t = evaluate(profile, r=ReviewerInputs(application_amount=1 * CR)).get("MB-HOLDING")
    assert t.status is S.COMPLIANT and "even if the whole application is allotted" in t.note


def test_holding_large_application_is_conditional_on_subscription(profile):
    t = evaluate(profile).get("MB-HOLDING")
    assert t.status is S.CONDITIONAL
    # 499,950 shares; below 2% of 20,000,000 means at most 399,999 shares, i.e. 5,333 lots
    assert abs(t.required_subscription - D(499_950) / (5_334 * 75)) < D("1e-20")
    assert t.condition == "QIB subscription of at least 1.25× (exactly: above 1.2497×)"
    assert "10x" in t.note  # scenario view for the reviewer


def test_holding_already_at_the_limit_is_breached(profile):
    r = ReviewerInputs(application_amount=10 * CR, existing_issuer_shares=D(400_000))
    t = evaluate(profile, r=r).get("MB-HOLDING")
    assert t.status is S.BREACHED and "already reaches the limit" in t.note


def test_without_an_application_the_allotment_rules_wait_for_the_reviewer(profile):
    res = evaluate(profile, r=ReviewerInputs())
    assert res.get("MB-HOLDING").status is S.MANUAL_REVIEW
    assert "not entered by the reviewer" in res.get("MB-HOLDING").note


# ------------------------------------------------------------------------------------------- allotment cap


def test_allotment_cap_depends_on_whether_existing_holdings_count(profile):
    r = ReviewerInputs(application_amount=10 * CR, issuer_industry="Aerospace and defence")
    t = evaluate(profile, r=r).get("MB-ALLOT")
    # Rs 10 crore against Rs 40 crore alone; the industry already holds 32.50 + 11.00 = 43.50 crore
    assert t.status is S.MANUAL_REVIEW and t.sensitive
    assert [x.status for x in t.readings] == [S.COMPLIANT, S.BREACHED]
    assert evaluate(profile, r=r, ctx=adopting({"MB-ALLOT": "alone"})).get("MB-ALLOT").status is S.COMPLIANT
    res = evaluate(profile, r=r, ctx=adopting({"MB-ALLOT": "with_existing"}))
    assert res.get("MB-ALLOT").status is S.BREACHED and "MB-ALLOT" in res.summary.deviations


def test_conditional_readings_needing_different_subscriptions_do_not_agree(profile):
    rule = AllotmentCapTest(id="MB-ALLOT", kind="allotment_max_amount", title="Cap", max_amount=D(15),
                            clause="Rs 15 crore.")
    policy = with_test(profile.policy, rule)
    r = ReviewerInputs(application_amount=20 * CR, issuer_industry="Industrial machinery")  # Rs 3.20 crore held
    t = evaluate(profile, policy=policy, r=r).get("MB-ALLOT")
    assert [x.status for x in t.readings] == [S.CONDITIONAL, S.CONDITIONAL]
    assert t.status is S.MANUAL_REVIEW and t.condition is None and t.required_subscription is None
    assert "at least 1.34×" in t.note and "at least 1.70×" in t.note
    adopted = evaluate(profile, policy=policy, r=r, ctx=adopting({"MB-ALLOT": "with_existing"})).get("MB-ALLOT")
    assert adopted.status is S.CONDITIONAL and adopted.condition.startswith("QIB subscription of at least 1.70×")
    assert D("1.69") < adopted.required_subscription < D("1.70")
    assert adopted.note.count("proportionate QIB allotment") == 1


def test_allotment_cap_needs_the_industry_for_the_aggregate_reading(profile):
    t = evaluate(profile).get("MB-ALLOT")
    assert t.readings[1].status is S.MANUAL_REVIEW and "industry and business group are not entered" in \
        t.readings[1].note


def test_untagged_holdings_cannot_be_placed(profile):
    holdings = profile.bank.exposure.holdings + (
        profile.bank.exposure.holdings[0].model_copy(update={"name": "Untagged Ltd", "industry": None, "group": None,
                                                             "amount": D(0)}),)
    bank = profile.bank.model_copy(update={"exposure": profile.bank.exposure.model_copy(update={"holdings": holdings})})
    r = ReviewerInputs(application_amount=10 * CR, issuer_industry="Packaged foods")
    t = evaluate(profile, r=r, bank=bank).get("MB-ALLOT")
    assert t.readings[1].status is S.MANUAL_REVIEW and "Untagged Ltd" in t.readings[1].note


def test_profile_order_is_only_the_proposal_shown_at_g0(profile):
    rule = AllotmentCapTest(id="MB-ALLOT", kind="allotment_max_amount", title="Cap", max_amount=D(40),
                            definitions=("with_existing", "alone"), clause="Rs 40 crore.")
    policy = with_test(profile.policy, rule)
    r = ReviewerInputs(application_amount=10 * CR, issuer_industry="Aerospace and defence")
    assert evaluate(profile, r=r, policy=policy).get("MB-ALLOT").status is S.MANUAL_REVIEW  # order decides nothing
    choice = next(c for c in readings_to_adopt(policy) if c.test_id == "MB-ALLOT")
    assert choice.proposed == "with_existing" and [d for d, _ in choice.options] == ["with_existing", "alone"]


# ------------------------------------------------------------------------------------------- track record


@pytest.mark.parametrize("incorporated, expected", [
    (date(2022, 10, 15), S.COMPLIANT),  # exactly four years on the testing date
    (date(2022, 10, 16), S.BREACHED),  # one day short
    (date(2020, 2, 29), S.COMPLIANT),
])
def test_track_record_boundary(profile, incorporated, expected):
    t = evaluate(profile, facts=demo_facts(incorporated=incorporated)).get("MB-TRACK")
    assert t.status is expected


def test_track_record_leap_day_anniversary(profile):
    rule = TrackRecordTest(id="MB-TRACK", kind="track_record_min_years", title="Track", years=7, clause="Seven.")
    policy = with_test(profile.policy, rule)  # the demo policy takes effect on 2026-04-01, so test in 2027
    early = PolicyContext(as_of=date(2027, 2, 27), bank_params_age_days=15)
    later = PolicyContext(as_of=date(2027, 2, 28), bank_params_age_days=15)
    facts = demo_facts(incorporated=date(2020, 2, 29))
    assert evaluate(profile, policy=policy, facts=facts, ctx=early).get("MB-TRACK").status is S.BREACHED
    assert evaluate(profile, policy=policy, facts=facts, ctx=later).get("MB-TRACK").status is S.COMPLIANT


# ------------------------------------------------------------------------------------------- listing


def test_listing(profile):
    assert evaluate(profile).get("MB-EXCHANGE").status is S.COMPLIANT
    sme = evaluate(profile, facts=demo_facts(listing="NSE Emerge")).get("MB-EXCHANGE")
    assert sme.status is S.MANUAL_REVIEW and "confirm the board" in sme.note
    assert evaluate(profile, facts=demo_facts(listing="MSE")).get("MB-EXCHANGE").status is S.BREACHED


# ------------------------------------------------------------------------------------------- SAST, stop-loss


def test_sast_depends_on_which_obligation_the_policy_means(profile):
    r = ReviewerInputs(application_amount=22 * CR)  # 1,099,950 shares: 5.50% of 20,000,000, within the QIB portion
    t = evaluate(profile, r=r).get("MB-SAST")
    assert [(x.definition, x.status) for x in t.readings] == [("disclosure", S.CONDITIONAL),
                                                              ("open_offer", S.COMPLIANT)]
    assert t.status is S.MANUAL_REVIEW and t.condition is None
    assert t.actual == "5.50% of post-issue shares if the whole application were allotted"
    adopted = evaluate(profile, r=r, ctx=adopting({"MB-SAST": "disclosure"})).get("MB-SAST")
    assert adopted.status is S.CONDITIONAL
    assert adopted.condition == "QIB subscription of at least 1.10× (exactly: above 1.0999×)"
    assert adopted.note.count("proportionate QIB allotment") == 1
    assert evaluate(profile, r=r, ctx=adopting({"MB-SAST": "open_offer"})).get("MB-SAST").status is S.COMPLIANT
    small = evaluate(profile).get("MB-SAST")  # Rs 10 crore stays below 5% at any subscription: readings agree
    assert small.status is S.COMPLIANT and not small.sensitive


def test_stop_loss_applies_after_listing(profile):
    t = evaluate(profile).get("MB-STOPLOSS")
    assert t.status is S.MONITORING and t.actual == "trigger ₹186.00 per share (₹14.00 below the bid price)"


# ------------------------------------------------------------------------------------------- limits


def test_limits_compliant_and_borrower_limits_need_credit_confirmation(profile):
    res = evaluate(profile)
    single = res.get("MB-LIMITS:L-INT-SINGLE")
    assert single.status is S.COMPLIANT and single.severity == "major"
    assert res.get("MB-LIMITS:L-REG-SINGLE").severity == "critical"
    borrower = res.get("MB-LIMITS:L-CR-SINGLE")
    assert borrower.status is S.MANUAL_REVIEW
    assert [x.status for x in borrower.readings] == [S.MANUAL_REVIEW, S.COMPLIANT]


def test_limit_breach_states_how_far_to_reduce(profile):
    exposure = profile.bank.exposure.model_copy(update={"mainboard_ipo_outstanding": D(1495) * CR})
    bank = profile.bank.model_copy(update={"exposure": exposure})
    t = evaluate(profile, bank=bank).get("MB-LIMITS:L-INT-TOTAL")
    assert t.status is S.BREACHED
    assert t.condition == "the application is reduced to at most 2,50,000 shares"  # Rs 5 crore of headroom at 200


def test_inconsistent_exposure_inputs_send_the_all_forms_limit_to_review(profile):
    exposure = profile.bank.exposure.model_copy(update={"direct_capital_market": D(3400) * CR})
    bank = profile.bank.model_copy(update={"exposure": exposure})
    res = evaluate(profile, bank=bank)
    assert res.get("MB-LIMITS:L-REG-ALL-FORMS").status is S.MANUAL_REVIEW
    assert "cannot both be right" in res.get("MB-LIMITS:L-REG-ALL-FORMS").note
    assert "uses the larger direct figure" in res.get("MB-LIMITS:L-REG-DIRECT").note


def test_stale_exposure_inputs_send_limits_to_review(profile):
    res = evaluate(profile, ctx=PolicyContext(as_of=AS_OF, bank_params_age_days=120))
    t = res.get("MB-LIMITS:L-INT-SINGLE")
    assert t.status is S.MANUAL_REVIEW and "120 days old" in t.note


def test_largest_application_is_reported_as_a_ceiling(profile):
    res = evaluate(profile)
    assert res.summary.ceiling.startswith("largest application the limits allow: 41,64,975 shares")
    assert "not a recommendation" in res.summary.ceiling


# ------------------------------------------------------------------------------------------- manual rules


def test_manual_rules_bring_their_evidence(profile):
    res = evaluate(profile)
    assert res.get("MB-LEGAL").actual == "Litigation summary (offer document): Against the company: 2 tax proceedings"
    assert res.get("MB-RBI-LIST").note.endswith("and a dated attestation")
    assert "No match" in res.get("MB-CONFLICT").actual


def test_relationship_match_is_flagged_and_raised_to_critical(profile):
    t = evaluate(profile, facts=demo_facts(directors=("Demo Avionics Limited",))).get("MB-CONFLICT")
    assert t.status is S.MANUAL_REVIEW and t.severity == "critical" and t.actual.startswith("ATTENTION")


def test_financial_sector_rules(profile):
    assert evaluate(profile).get("MB-FI-CAPITAL").status is S.NOT_APPLICABLE
    t = evaluate(profile, x=demo_inputs(company="Demo Finance Limited")).get("MB-FI-CAPITAL")
    assert t.status is S.MANUAL_REVIEW


# ------------------------------------------------------------------------------------------- decisions


def _decision(test_id: str, status: S = S.COMPLIANT) -> ReviewerDecision:
    return ReviewerDecision(test_id=test_id, status=status, rationale="Read the litigation section in full.",
                            decided_by="Treasury analyst", decided_at=datetime(2026, 10, 14, 11, 0, tzinfo=IST))


def test_reviewer_decides_manual_rules_only(profile):
    ctx = PolicyContext(as_of=AS_OF, bank_params_age_days=15, decisions={"MB-LEGAL": _decision("MB-LEGAL")})
    t = evaluate(profile, ctx=ctx).get("MB-LEGAL")
    assert t.status is S.COMPLIANT and t.computed is S.MANUAL_REVIEW and t.decision.decided_by == "Treasury analyst"
    with pytest.raises(PolicyError, match="concluded by the engine"):
        evaluate(profile, ctx=PolicyContext(as_of=AS_OF, decisions={"MB-HOLDING": _decision("MB-HOLDING")}))
    with pytest.raises(PolicyError, match="for unknown tests"):
        evaluate(profile, ctx=PolicyContext(as_of=AS_OF, decisions={"MB-NOPE": _decision("MB-NOPE")}))
    with pytest.raises(ValueError, match="compliant, breached or not applicable"):
        _decision("MB-LEGAL", S.CONDITIONAL)


def test_after_g0_and_the_reviewers_calls_only_conditions_remain(profile):
    rule = MetricMinTest(id="MB-MCAP", kind="metric_min", title="Market cap", metric="post_issue_market_cap",
                         min_value=D(300), clause="At least Rs 300 crore.")
    policy = with_test(profile.policy, rule)
    proposals = {c.test_id: c.proposed for c in readings_to_adopt(policy)}
    first = evaluate(profile, policy=policy, ctx=adopting(proposals))
    manual = [t.test_id for t in first.tests if t.status is S.MANUAL_REVIEW]
    assert "MB-RATING" not in manual and "MB-LEGAL" in manual  # readings settled at G0; judgements left to people
    res = evaluate(profile, policy=policy, ctx=adopting(proposals, decisions={m: _decision(m) for m in manual}))
    assert res.summary.outcome == "eligible_subject_to_conditions"
    assert res.summary.strictest_condition.startswith("a QIB subscription of at least 1.25×")


def test_g0_offers_every_rule_with_alternative_readings(profile):
    offered = [(c.board, c.test_id, c.proposed) for c in readings_to_adopt(profile.policy)]
    assert offered == [("mainboard", "MB-RATING", "bank_facilities"), ("mainboard", "MB-FLOAT", "template"),
                       ("mainboard", "MB-ALLOT", "alone"), ("mainboard", "MB-SAST", "disclosure"),
                       ("sme", "SME-FLOAT", "template"), ("sme", "SME-SAST", "disclosure")]
    choice = readings_to_adopt(profile.policy)[0]
    assert choice.options[1] == ("issuer", "Issuer rating (a rating of the company itself)") and choice.clause


def test_adopted_readings_must_name_such_a_rule_and_one_of_its_readings(profile):
    with pytest.raises(PolicyError, match="not a rule with alternative readings"):
        evaluate(profile, ctx=adopting({"MB-HOLDING": "alone"}))
    with pytest.raises(PolicyError, match="'outlook' is not one of its readings"):
        evaluate(profile, ctx=adopting({"MB-RATING": "outlook"}))
    with pytest.raises(PolicyError, match="not a rule with alternative readings"):
        evaluate(profile, ctx=adopting({"MB-NOPE": "alone"}))
    assert evaluate(profile, ctx=adopting({"SME-FLOAT": "tradable"})).summary  # one G0 covers every board


def test_the_adopted_reading_is_part_of_the_fingerprint(profile):
    rule = FreeFloatTest(id="MB-FLOAT", kind="free_float_min", title="Free float", min_pct=D(25), clause="25%.")
    policy = with_test(profile.policy, rule)
    template = evaluate(profile, policy=policy, ctx=adopting({"MB-FLOAT": "template"}))
    offer = evaluate(profile, policy=policy, ctx=adopting({"MB-FLOAT": "offer_post"}))
    assert template.get("MB-FLOAT").status is offer.get("MB-FLOAT").status is S.COMPLIANT
    assert template.summary.fingerprint != offer.summary.fingerprint  # same answer, different basis


def test_empty_board_is_never_eligible(profile):
    policy = profile.policy.model_copy(update={"boards": {"mainboard": profile.policy.tests_for("mainboard")}})
    with pytest.raises(PolicyError, match="no rules for the sme board"):
        evaluate(profile, policy=policy, board="sme")


def test_indian_digit_grouping():
    assert [indian(n) for n in (999, 1000, 499_950, 8_499_981, 57_282_100, -1_234_567)] == [
        "999", "1,000", "4,99,950", "84,99,981", "5,72,82,100", "-12,34,567"]


def test_audit_times_must_carry_a_time_zone():
    with pytest.raises(ValueError, match="time zone"):
        ReviewerDecision(test_id="MB-LEGAL", status=S.COMPLIANT, rationale="Read the section in full.",
                         decided_by="Treasury analyst", decided_at=datetime(2026, 10, 14, 11, 0))
    with pytest.raises(ValueError, match="time zone"):
        PolicyConfirmation(version="v1", source_sha256="a" * 64, confirmed_by="Checker",
                           confirmed_at=datetime(2026, 10, 14, 11, 0))


def test_repeat_runs_give_the_same_fingerprint_and_changes_do_not(profile):
    first, second = evaluate(profile), evaluate(profile)
    assert first.summary.fingerprint == second.summary.fingerprint
    other = evaluate(profile, r=ReviewerInputs(application_amount=11 * CR))
    assert other.summary.fingerprint != first.summary.fingerprint


def test_empty_relationship_list_is_not_reported_as_no_match(profile):
    bank = profile.bank.model_copy(update={"relationships": ()})
    t = evaluate(profile, bank=bank).get("MB-CONFLICT")
    assert t.status is S.MANUAL_REVIEW and t.actual is None and "bank relationships list" in t.note


def test_sme_board_uses_its_own_rules(profile):
    x = demo_inputs(board="sme")
    res = evaluate(profile, x=x, r=ReviewerInputs(application_amount=2 * CR), board="sme",
                   facts=demo_facts(listing="NSE Emerge"))
    assert [t.test_id for t in res.tests][:2] == ["SME-PROFIT", "SME-FLOAT"]
    assert res.get("SME-EXCHANGE").status is S.COMPLIANT
    assert res.get("SME-LIMITS:L-INT-SME").status is S.COMPLIANT
    assert "MB-MCAP" not in {t.test_id for t in res.tests}


def test_reviewer_notes_never_change_a_status(profile):
    ctx = PolicyContext(as_of=AS_OF, bank_params_age_days=15, notes={"MB-HOLDING": "Discussed with the dealer."},
                        decisions={"MB-LEGAL": _decision("MB-LEGAL")})
    res = evaluate(profile, ctx=ctx)
    assert res.get("MB-HOLDING").status is S.CONDITIONAL
    assert res.get("MB-HOLDING").reviewer_note == "Discussed with the dealer."
    assert res.get("MB-LEGAL").reviewer_note.startswith("Treasury analyst, 14 Oct 2026, 11:00 IST: Read")
