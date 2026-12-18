"""Valuation: EPS, P/E, P/B, the peer set and the premium or discount to peers.

Two bases, both kept:
- template: the bank's working. EPS = latest full-year PAT, annualised by months (12 for a full year), divided
  by PRE-issue shares; P/B = market cap ÷ (net worth + issue size + annualised PAT).
- standard (Data Document 4.3): P/E = issue price ÷ RHP restated diluted EPS; P/B = issue price ÷ NAV per share;
  peer median; premium = IPO multiple ÷ peer median − 1.
A loss gives P/E "not meaningful". A stub period is never annualised by the standard basis.
"""

from __future__ import annotations

from decimal import Decimal
from statistics import median

from ipo_note.calc.core import HUNDRED, MetricBook, NotMeaningful, Q, const, div, missing
from ipo_note.calc.inputs import CalcInputs, ReviewerInputs, TemplateConventions
from ipo_note.calc.issue import POINTS, price_at
from ipo_note.records import Basis


def _pe(price: Decimal, eps: Decimal) -> Decimal:
    if eps <= 0:
        raise NotMeaningful("earnings per share is zero or negative (a loss)")
    return price / eps


def compute_valuation(book: MetricBook, x: CalcInputs, r: ReviewerInputs, tc: TemplateConventions) -> None:
    pat_latest = x.latest_fiscal_year("rhp.pat")
    eps_latest = x.latest_fiscal_year("rhp.eps_diluted")
    nav_latest = x.latest_fiscal_year("rhp.nav_per_share")
    nw_latest = x.latest_fiscal_year("rhp.net_worth")
    fy_pat = pat_latest[1] if pat_latest else missing("rhp.pat", "latest full-year PAT", "rupee", "no full fiscal year found")
    fy_label = pat_latest[0].label if pat_latest else None

    # ---- EPS and P/E, template basis (annualised PAT ÷ pre-issue shares)
    annual_pat = book.add(
        "valuation.annualised_pat#template", "PAT annualised by the working", basis=Basis.TEMPLATE, unit="rupee",
        period=fy_label, formula="latest full-year PAT ÷ months in the period × 12",
        inputs=[fy_pat, const(12, "months in the period", "months", ref="period.months", assumed=False),
                tc.q("annualise_months", "months in a year", "months")],
        compute=lambda pat, months, year: pat / months * year,
    )
    eps_t = book.add(
        "valuation.eps#template", "EPS used by the working", basis=Basis.TEMPLATE, unit="rupee_per_share", period=fy_label,
        formula="annualised PAT ÷ pre-issue shares", inputs=[annual_pat, x.pre_issue_shares],
        compute=lambda pat, n: div(pat, n, "pre-issue shares"),
        note="the working divides by pre-issue shares; with a fresh issue this overstates EPS against the post-issue base",
    )
    eps_s = eps_latest[1] if eps_latest else missing("rhp.eps_diluted", "diluted EPS", "rupee_per_share",
                                                     "no full-year diluted EPS found")
    eps_label = eps_latest[0].label if eps_latest else None
    for point in POINTS:
        price = price_at(x, point)
        book.add(f"valuation.pe@{point}#template", f"P/E at the {point}", basis=Basis.TEMPLATE, unit="multiple",
                 period=fy_label, formula=f"price ({point}) ÷ EPS used by the working", inputs=[price, eps_t],
                 compute=_pe)
        book.add(f"valuation.pe@{point}#standard", f"P/E at the {point}", basis=Basis.STANDARD, unit="multiple",
                 period=eps_label, formula=f"price ({point}) ÷ restated diluted EPS (offer document)",
                 inputs=[price, eps_s], compute=_pe)
        book.add(f"valuation.pe_post_issue@{point}", f"P/E on post-issue shares at the {point}", basis=Basis.STANDARD,
                 unit="multiple", period=fy_label, formula=f"market capitalisation ({point}) ÷ latest full-year PAT",
                 inputs=[book.q(f"valuation.market_cap@{point}"), fy_pat], compute=_pe,
                 note="fully diluted for the post-issue share count")

    # ---- P/B, template basis: market cap ÷ (net worth + issue size + annualised PAT)
    if r.template_net_worth is not None:
        net_worth = Q(r.template_net_worth, "reviewer.template_net_worth", "net worth used by the working", "rupee",
                      note=r.template_net_worth_source)
    elif nw_latest:
        net_worth = nw_latest[1].renamed(f"net worth {nw_latest[0].label} (offer document)")
    else:
        net_worth = missing("rhp.net_worth", "net worth", "rupee", "no full-year net worth found")
    mcap_cap = book.q("valuation.market_cap@cap")
    book.add(
        "valuation.pb@cap#template", "Price to book at the cap", basis=Basis.TEMPLATE, unit="multiple",
        formula="market capitalisation (cap) ÷ (net worth + issue size + annualised PAT)",
        inputs=[mcap_cap, net_worth, book.q("issue.size@cap"), annual_pat],
        compute=lambda m, nw, size, pat: div(m, nw + size + pat, "net worth + issue size + PAT"),
        note="the working adds the whole issue size to net worth although its label says fresh issue",
    )
    book.add(
        "valuation.pb_fresh_only@cap#template", "Price to book at the cap, template formula with the fresh issue only",
        basis=Basis.TEMPLATE, unit="multiple",
        formula="market capitalisation (cap) ÷ (net worth + fresh issue amount + annualised PAT)",
        inputs=[mcap_cap, net_worth, book.q("issue.fresh_amount@cap"), annual_pat],
        compute=lambda m, nw, fresh, pat: div(m, nw + fresh + pat, "net worth + fresh issue + PAT"),
        note="only fresh-issue proceeds add to the company's book; offer-for-sale proceeds go to the sellers",
    )
    nav = nav_latest[1] if nav_latest else missing("rhp.nav_per_share", "NAV per share", "rupee_per_share",
                                                   "no full-year NAV per share found")
    for point in POINTS:
        book.add(f"valuation.pb@{point}#standard", f"Price to book at the {point}", basis=Basis.STANDARD,
                 unit="multiple", period=nav_latest[0].label if nav_latest else None,
                 formula=f"price ({point}) ÷ NAV per share (offer document)", inputs=[price_at(x, point), nav],
                 compute=lambda p, b: div(p, b, "NAV per share"))

    _peers(book, x)
    revenue = x.latest_fiscal_year("rhp.revenue")
    for point in POINTS:
        book.add(f"valuation.price_to_sales@{point}", f"Market capitalisation to revenue at the {point}",
                 basis=Basis.STANDARD, unit="multiple", period=revenue[0].label if revenue else None,
                 formula=f"market capitalisation ({point}) ÷ latest full-year revenue from operations",
                 inputs=[book.q(f"valuation.market_cap@{point}"),
                         revenue[1] if revenue else missing("rhp.revenue", "revenue", "rupee")],
                 compute=lambda m, rev: div(m, rev, "revenue"))


def _peers(book: MetricBook, x: CalcInputs) -> None:
    """Peer P/E statistics over listed peers with a stated P/E; the inclusion rationale is recorded."""
    included = [p for p in x.peers if not p.is_issuer and p.pe.ok]
    excluded = [p for p in x.peers if not p.is_issuer and not p.pe.ok]
    rationale = "peers listed in the offer document's basis for offer price, issuer row excluded"
    if excluded:
        rationale += "; left out (no stated P/E): " + ", ".join(p.name for p in excluded)
    pes = [p.pe for p in included]
    if not pes:
        pes = [missing("rhp.peers.pe", "peer P/E", "multiple", "no listed peer with a stated P/E")]
    stats = (
        ("highest", "Highest peer P/E", "largest peer P/E", lambda *v: max(v)),
        ("lowest", "Lowest peer P/E", "smallest peer P/E", lambda *v: min(v)),
        ("average", "Average peer P/E", "arithmetic mean of the peer P/Es", lambda *v: sum(v, Decimal(0)) / len(v)),
        ("median", "Median peer P/E", "median of the peer P/Es", lambda *v: Decimal(median(v))),
    )
    for key, name, formula, fn in stats:
        book.add(f"valuation.peer_pe.{key}", name, basis=Basis.STANDARD, unit="multiple", formula=formula,
                 inputs=pes, compute=fn, note=rationale)
    book.add("valuation.peer_count", "Peers in the comparison", unit="count", formula="peers with a stated P/E",
             inputs=[const(len(included), "peers with a stated P/E", "count", ref="derived.peer_count", assumed=False)],
             compute=lambda n: n, note=rationale)
    for point in POINTS:
        pe = book.q(f"valuation.pe@{point}#standard")
        for key in ("median", "average"):
            book.add(f"valuation.premium_to_peer_{key}@{point}", f"Premium (discount) to the peer {key} P/E at the {point}",
                     basis=Basis.STANDARD, unit="percent",
                     formula=f"(P/E at the {point} ÷ peer {key} P/E − 1) × 100",
                     inputs=[pe, book.q(f"valuation.peer_pe.{key}")],
                     compute=lambda own, peer: (div(own, peer, f"peer {key} P/E") - 1) * HUNDRED)
