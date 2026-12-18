"""Issue structure: shares offered, issue size, category amounts, full book, maximum bid and market capitalisation.

Price points: every price-dependent metric is computed at the floor and the cap of the band. A fresh issue
stated as an amount ("aggregating up to Rs X million") has a price-dependent share count: amount ÷ price,
rounded down to whole shares (the prospectus fixes the exact number).
"""

from __future__ import annotations

from decimal import Decimal

from ipo_note.calc.core import HUNDRED, MetricBook, Q, div, floor_int, whole_lots
from ipo_note.calc.inputs import CalcInputs, TemplateConventions
from ipo_note.records import Basis

POINTS = ("floor", "cap")


def price_at(x: CalcInputs, point: str) -> Q:
    return x.price_floor if point == "floor" else x.price_cap


def compute_issue(book: MetricBook, x: CalcInputs, tc: TemplateConventions) -> None:
    book.add(
        "issue.employee_discount_total", "Employee discount on the reservation", unit="rupee",
        formula="employee discount per share × employee reservation shares",
        inputs=[x.employee_discount, x.employee_shares], compute=lambda d, n: d * n,
    )
    for point in POINTS:
        price = price_at(x, point)
        fresh = _fresh_shares(book, x, point, price)
        offer = book.add(
            f"issue.offer_shares@{point}", "Shares offered", unit="shares",
            formula="fresh issue shares + offer-for-sale shares", inputs=[fresh, x.ofs_shares],
            compute=lambda f, o: f + o,
        )
        post = book.add(
            f"issue.post_issue_shares@{point}", "Post-issue shares", unit="shares",
            formula="pre-issue shares + fresh issue shares", inputs=[x.pre_issue_shares, fresh],
            compute=lambda pre, f: pre + f,
        )
        book.add(
            f"valuation.market_cap@{point}", f"Post-issue market capitalisation at the {point}", unit="rupee",
            formula=f"post-issue shares × price ({point})", inputs=[post, price], compute=lambda n, p: n * p,
        )
        book.add(
            f"issue.post_issue_capital@{point}", "Post-issue share capital (face value)", unit="rupee",
            formula="post-issue shares × face value", inputs=[post, x.face_value], compute=lambda n, fv: n * fv,
        )
        _issue_size(book, x, point, price, offer)

    book.add("issue.pre_issue_capital", "Pre-issue share capital (face value)", unit="rupee",
             formula="pre-issue shares × face value", inputs=[x.pre_issue_shares, x.face_value],
             compute=lambda n, fv: n * fv)
    _categories(book, x, tc)
    _maximum_bid(book, x)


def _fresh_shares(book: MetricBook, x: CalcInputs, point: str, price: Q) -> Q:
    if x.fresh_shares.ok or not x.fresh_amount.ok:
        return x.fresh_shares
    return book.add(
        f"issue.fresh_shares@{point}", "Fresh issue shares implied by the amount", unit="shares",
        formula=f"fresh issue amount ÷ price ({point}), rounded down to whole shares",
        inputs=[x.fresh_amount, price], compute=lambda amount, p: floor_int(div(amount, p, "price")),
        note="the offer document states the fresh issue as an amount; the prospectus fixes the share count",
    )


def _issue_size(book: MetricBook, x: CalcInputs, point: str, price: Q, offer: Q) -> None:
    discount_total = book.q("issue.employee_discount_total")
    if point == "floor":
        book.add(
            "issue.size@floor#template", "Issue size at the floor", basis=Basis.TEMPLATE, unit="rupee",
            formula="shares offered × floor price (the employee discount is not deducted)",
            inputs=[offer, price], compute=lambda n, p: n * p,
        )
        book.add(
            "issue.size@floor#standard", "Issue size at the floor", basis=Basis.STANDARD, unit="rupee",
            formula="shares offered × floor price − employee discount × employee reservation shares",
            inputs=[offer, price, discount_total], compute=lambda n, p, d: n * p - d,
        )
        return
    book.add(
        "issue.size@cap", "Issue size at the cap", unit="rupee",
        formula="shares offered × cap price − employee discount × employee reservation shares",
        inputs=[offer, price, discount_total], compute=lambda n, p, d: n * p - d,
    )
    fresh = x.fresh_shares if x.fresh_shares.ok or not x.fresh_amount.ok else book.q("issue.fresh_shares@cap")
    book.add("issue.fresh_amount@cap", "Fresh issue at the cap", unit="rupee", formula="fresh issue shares × cap price",
             inputs=[fresh, price], compute=lambda n, p: n * p)
    book.add("issue.ofs_amount@cap", "Offer for sale at the cap", unit="rupee",
             formula="offer-for-sale shares × cap price", inputs=[x.ofs_shares, price], compute=lambda n, p: n * p)


def _categories(book: MetricBook, x: CalcInputs, tc: TemplateConventions) -> None:
    """Category amounts at the cap (employees pay the discounted price) and the full book."""
    cap = x.price_cap
    rows = (
        ("qib_net", "QIB portion net of anchor", x.qib_net_shares),
        ("anchor", "Anchor portion", x.anchor_shares),
        ("nib", "NIB portion", x.nib_shares),
        ("retail", "Retail portion", x.retail_shares),
        ("shareholder", "Shareholder reservation", x.shareholder_shares),
    )
    amounts = {}
    for key, label, shares in rows:
        amounts[key] = book.add(f"issue.category_amount.{key}@cap", f"{label} at the cap", unit="rupee",
                                formula=f"{label.lower()} shares × cap price", inputs=[shares, cap],
                                compute=lambda n, p: n * p)
    amounts["employee"] = book.add(
        "issue.category_amount.employee@cap", "Employee reservation at the employee price", unit="rupee",
        formula="employee reservation shares × (cap price − employee discount)",
        inputs=[x.employee_shares, cap, x.employee_discount], compute=lambda n, p, d: n * (p - d),
    )
    total = book.add(
        "issue.category_amount.total@cap", "Issue size from the category split", unit="rupee",
        formula="sum of the category amounts at the cap",
        inputs=[amounts[k] for k in ("qib_net", "anchor", "nib", "retail", "employee", "shareholder")],
        compute=lambda *a: sum(a, Decimal(0)),
    )
    total_shares = book.add(
        "issue.category_shares.total", "Shares in the category split", unit="shares",
        formula="QIB net + anchor + NIB + retail + employee + shareholder reservation shares",
        inputs=[x.qib_net_shares, x.anchor_shares, x.nib_shares, x.retail_shares, x.employee_shares, x.shareholder_shares],
        compute=lambda *a: sum(a, Decimal(0)),
    )
    for key, label, shares in rows[:4]:
        book.add(f"issue.category_pct.{key}", f"{label} as a share of the offer", unit="percent",
                 formula=f"{label.lower()} shares ÷ shares in the category split", inputs=[shares, total_shares],
                 compute=lambda n, t: div(n, t, "shares in the category split") * HUNDRED)

    net_of_reservations = book.add(
        "issue.net_offer_amount@cap#template", "Offer net of reservations at the cap", basis=Basis.TEMPLATE, unit="rupee",
        formula="category total − employee reservation − shareholder reservation",
        inputs=[total, amounts["employee"], amounts["shareholder"]], compute=lambda t, e, s: t - e - s,
    )
    theoretical = book.add(
        "issue.anchor_amount@cap#template", "Anchor portion assumed by the working", basis=Basis.TEMPLATE, unit="rupee",
        formula="offer net of reservations × QIB share × anchor share of QIB",
        inputs=[net_of_reservations, tc.q("qib_share_pct", "QIB share of the net offer", "percent"),
                tc.q("anchor_share_of_qib_pct", "anchor share of the QIB portion", "percent")],
        compute=lambda n, q, a: n * q / HUNDRED * a / HUNDRED,
    )
    book.add(
        "issue.full_book@cap#template", "Full book (net of anchor and reservations)", basis=Basis.TEMPLATE, unit="rupee",
        formula="offer net of reservations − anchor portion assumed at 60% of a 50% QIB portion",
        inputs=[net_of_reservations, theoretical], compute=lambda n, a: n - a,
    )
    book.add(
        "issue.full_book@cap#standard", "Full book (net of anchor and reservations)", basis=Basis.STANDARD, unit="rupee",
        formula="category total − employee reservation − shareholder reservation − actual anchor allocation",
        inputs=[total, amounts["employee"], amounts["shareholder"], amounts["anchor"]],
        compute=lambda t, e, s, a: t - e - s - a,
    )
    for basis in (Basis.TEMPLATE, Basis.STANDARD):
        book.add(f"issue.full_book_to_qib_ratio@cap#{basis.value}", "Full book as a multiple of the QIB portion",
                 basis=basis, unit="multiple", formula="full book ÷ QIB portion net of anchor",
                 inputs=[book.q(f"issue.full_book@cap#{basis.value}"), amounts["qib_net"]],
                 compute=lambda f, q: div(f, q, "QIB portion"))


def _maximum_bid(book: MetricBook, x: CalcInputs) -> None:
    """The largest QIB bid: the exchange's figure, and the same figure rebuilt from the offer structure."""
    book.add(
        "allotment.max_bid_shares#template", "Maximum QIB bid (shares)", basis=Basis.TEMPLATE, unit="shares",
        formula="maximum QIB bid value published by the exchange ÷ cap price",
        inputs=[x.max_bid_value_qib, x.price_cap], compute=lambda v, p: div(v, p, "cap price"),
    )
    offer = book.q("issue.offer_shares@cap")
    shares = book.add(
        "allotment.max_bid_shares#standard", "Maximum QIB bid (shares)", basis=Basis.STANDARD, unit="shares",
        formula="whole lots of (shares offered − anchor − employee − shareholder reservations) × lot",
        inputs=[offer, x.anchor_shares, x.employee_shares, x.shareholder_shares, x.lot_size],
        compute=lambda o, a, e, s, lot: whole_lots(o - a - e - s, lot) * lot,
    )
    book.add("allotment.max_bid_amount#standard", "Maximum QIB bid (amount)", basis=Basis.STANDARD, unit="rupee",
             formula="maximum QIB bid shares × cap price", inputs=[shares, x.price_cap], compute=lambda n, p: n * p)
