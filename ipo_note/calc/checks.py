"""Identity and cross-document checks: the same number reached two ways must agree.

Each failed check becomes an exception for the reviewer (conflicting values or document integrity); a check
that cannot run because an input is missing is reported as unresolved, never as passed.
"""

from __future__ import annotations

from decimal import Decimal

from ipo_note.calc.core import MetricBook
from ipo_note.calc.inputs import CalcInputs

_BASIS_NAMES = {
    "fin.pat_margin": "PAT ÷ revenue",
    "fin.pat_margin_on_total_income": "PAT ÷ total income",
    "fin.ronw_average": "average net worth",
    "fin.ronw_closing": "closing net worth",
}
CENT = Decimal("0.01")
HALF_CENT = Decimal("0.005")


def compute_checks(book: MetricBook, x: CalcInputs) -> None:
    offer = book.q("issue.offer_shares@cap", "shares offered (fresh + offer for sale)")
    book.check("issue.categories_add_up", "Category split adds up to the shares offered", offer,
               book.q("issue.category_shares.total", "sum of the category split"), severity="critical")
    nib_parts = book.add("issue.nib_parts", "NIB sub-categories", unit="shares", formula="NIB above + NIB up to Rs 10 lakh",
                         inputs=[x.nib_big_shares, x.nib_small_shares], compute=lambda a, b: a + b)
    book.check("issue.nib_parts_add_up", "NIB sub-categories add up to the NIB portion", x.nib_shares, nib_parts)
    net_offer = book.add("issue.net_offer_shares", "Offer net of anchor", unit="shares",
                         formula="shares offered − anchor allocation", inputs=[offer, x.anchor_shares],
                         compute=lambda o, a: o - a)
    book.check("issue.net_offer_matches_exchange", "Net offer published by the exchange = shares offered − anchor",
               net_offer, x.net_offer_shares_stated)
    book.check("issue.post_shares_match_offer_document", "Post-issue shares stated = pre-issue shares + fresh issue",
               book.q("issue.post_issue_shares@cap", "pre-issue shares + fresh issue"), x.post_issue_shares_stated,
               severity="critical")
    book.check("allotment.max_bid_matches_exchange", "Exchange's maximum QIB bid = offer structure rebuilt in whole lots",
               book.q("allotment.max_bid_shares#standard", "maximum QIB bid rebuilt"), x.max_bid_qty_qib)
    book.check("allotment.max_bid_value_matches_exchange", "Exchange's maximum QIB bid value = quantity × cap",
               book.q("allotment.max_bid_amount#standard", "maximum QIB bid value rebuilt"), x.max_bid_value_qib)
    if x.anchor_price.ok and x.price_cap.ok:
        book.check("anchor.price_within_band", "Anchor price is not above the cap of the band", x.price_cap,
                   x.anchor_price, at_most=True)
    _promoter_pct(book, x)
    _industry_pe(book, x)
    _stated_ratios(book, x)
    _nav(book, x)


def _promoter_pct(book: MetricBook, x: CalcInputs) -> None:
    computed = book.q("holding.promoter_pre_pct", "promoter holding computed from shares")
    # Shareholding patterns print percentages truncated or rounded to 2 places: allow one unit in the last place.
    book.check("holding.promoter_pct_matches_pattern", "Promoter holding stated in the shareholding pattern", computed,
               x.promoter_pre_pct_stated, tolerance=CENT, severity="minor",
               note="the pattern prints two decimals, truncated or rounded")


def _industry_pe(book: MetricBook, x: CalcInputs) -> None:
    for key in ("highest", "lowest", "average"):
        stated = x.industry_pe.get(key)
        if stated is None:
            continue
        book.check(f"valuation.industry_pe_{key}_matches_peers", f"Industry P/E ({key}) stated = computed from the peers",
                   book.q(f"valuation.peer_pe.{key}", f"peer P/E ({key}) computed"), stated, tolerance=HALF_CENT,
                   severity="minor", note="stated to two decimals")


def _stated_ratios(book: MetricBook, x: CalcInputs) -> None:
    """Compare the ratios the offer document prints with the same ratios computed from its own statements."""
    pairs = (
        ("rhp.ebitda_margin", "fin.ebitda_margin", "EBITDA margin"),
        ("rhp.pat_margin", "fin.pat_margin", "PAT margin"),
        ("rhp.revenue_growth", "fin.revenue_growth", "revenue growth"),
        ("rhp.ronw", "fin.ronw_average", "RoNW"),
    )
    for field_id, metric, label in pairs:
        for period, stated in x.series(field_id).items():
            if not stated.ok or not period.fiscal_year:
                continue
            candidates = [metric]
            if metric == "fin.pat_margin":
                candidates.append("fin.pat_margin_on_total_income")
            if metric == "fin.ronw_average":
                candidates.append("fin.ronw_closing")
            computed = [(m, book.q(f"{m}@{period.label}")) for m in candidates]
            usable = [(m, q) for m, q in computed if q.ok]
            if not usable:
                continue
            best_metric, best = min(usable, key=lambda pair: abs(pair[1].amount - stated.amount))
            basis = _BASIS_NAMES.get(best_metric, "the statements")
            check_id = f"{field_id}_matches_statements@{period.label}"
            description = f"{label} {period.label} as printed = computed from the statements"
            record = book.check(check_id, description, best, stated, tolerance=HALF_CENT, severity="info",
                                note=f"closest basis: {basis}")
            untestable = [m for m, q in computed if not q.ok]
            if record.passed is False and untestable:
                # Another basis could explain the printed figure but cannot be computed from the summary.
                book.checks[check_id] = record.model_copy(update={
                    "passed": None,
                    "note": "could not confirm: the printed figure may use "
                            + ", ".join(_BASIS_NAMES.get(m, m) for m in untestable)
                            + ", which needs figures the summary statements do not give (for example the opening "
                              "balance of the earliest year)",
                })


def _nav(book: MetricBook, x: CalcInputs) -> None:
    """NAV per share ≈ net worth ÷ shares outstanding (pre-issue shares stand in for the period-end count)."""
    for period, nav in x.series("rhp.nav_per_share").items():
        if not nav.ok:
            continue
        match = [q for p, q in x.series("rhp.net_worth").items() if p.end == period.end]
        if not match:
            continue
        computed = book.add(f"fin.nav_per_share@{period.label}", "NAV per share from net worth", unit="rupee_per_share",
                            period=period.label, formula="net worth ÷ pre-issue shares",
                            inputs=[match[0], x.pre_issue_shares], compute=lambda nw, n: nw / n,
                            note="assumes no change in the share count after the balance-sheet date")
        book.check(f"rhp.nav_matches_net_worth@{period.label}", f"NAV per share {period.label} as printed = net worth ÷ "
                   "shares", computed, nav, tolerance=CENT, severity="info")

