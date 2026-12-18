"""Application, expected allotment and the subscription thresholds that make compliance conditional.

The bank bids for a large part of the net book and checks holding and concentration on the EXPECTED allotment.
QIB bids cannot be withdrawn or lowered, so the allotment depends on the QIB subscription multiple s:
allotment(s) = whole lots of (application ÷ s), and the whole application when s is 1 or less. For each rule the
engine finds the smallest s that keeps the allotment within the rule (exact, lot by lot).

Template basis: the working divides the application AMOUNT by s and by the price, then rounds lots down only
for display. Standard basis: the application is first made lot-exact (the exchange accepts whole lots only).
Simplifications, stated on every threshold: proportionate QIB allotment, the 5% mutual-fund reservation inside
the QIB portion and any spill-over from undersubscribed categories are ignored (as in the working).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ipo_note.calc.core import (
    HUNDRED,
    LAKH,
    ONE,
    ZERO,
    CalcError,
    MetricBook,
    NotMeaningful,
    Q,
    ceil_places,
    const,
    div,
    floor_int,
    missing,
    plain,
    round_down,
    whole_lots,
)
from ipo_note.calc.inputs import CalcInputs, ReviewerInputs
from ipo_note.records import Basis

ASSUMPTIONS = ("proportionate QIB allotment; the mutual-fund reservation inside the QIB portion and spill-over from "
               "undersubscribed categories are ignored, as in the working")


@dataclass(frozen=True)
class AllotmentRules:
    """Thresholds taken from the policy profile (never hard-coded here)."""

    holding_max_pct: Q | None = None
    holding_strict: bool = True
    allotment_cap: Q | None = None  # rupees
    existing_industry_group: Q | None = None  # rupees already held in the issuer's industry or group
    sast_disclosure_pct: Q | None = None
    open_offer_pct: Q | None = None


def _bid_price(x: CalcInputs, r: ReviewerInputs) -> Q:
    if r.bid_price is None:
        return x.price_cap.renamed("bid price (cap of the band)")
    price = Q(r.bid_price, "reviewer.bid_price", "bid price", "rupee_per_share")
    if x.price_floor.ok and x.price_cap.ok and not (x.price_floor.amount <= r.bid_price <= x.price_cap.amount):
        return Q(None, price.ref, price.name, price.unit, note=f"({plain(r.bid_price)}) is outside the price band")
    return price


def compute_allotment(book: MetricBook, x: CalcInputs, r: ReviewerInputs, rules: AllotmentRules) -> None:
    price = _bid_price(x, r)
    lot = x.lot_size
    post = book.add("allotment.post_issue_shares@bid", "Post-issue shares at the bid price", unit="shares",
                    formula="pre-issue shares + fresh issue shares (amount ÷ bid price when stated as an amount)",
                    inputs=[x.pre_issue_shares, _fresh_at(x, price)], compute=lambda pre, f: pre + f)

    if r.application_shares is not None:
        entered = Q(r.application_shares, "reviewer.application_shares", "application entered (shares)", "shares")
        amount_t = book.add("allotment.application_amount#template", "Application amount", basis=Basis.TEMPLATE,
                            unit="rupee", formula="application shares × bid price", inputs=[entered, price],
                            compute=lambda n, p: n * p)
        shares_t = entered
    else:
        amount_t = r.q("application_amount", "application amount", "rupee")
        shares_t = book.add("allotment.application_shares#template", "Application (shares)", basis=Basis.TEMPLATE,
                            unit="shares", formula="application amount ÷ bid price (not rounded to lots)",
                            inputs=[amount_t, price], compute=lambda a, p: div(a, p, "bid price"))
    shares_s = book.add(
        "allotment.application_shares#standard", "Application (shares, whole lots)", basis=Basis.STANDARD, unit="shares",
        formula="whole lots of the application × lot", inputs=[shares_t, lot],
        compute=lambda n, l: whole_lots(n, l) * l,
        note="the exchange accepts bids in whole lots only",
    )
    book.add("allotment.application_amount#standard", "Application amount (whole lots)", basis=Basis.STANDARD,
             unit="rupee", formula="application shares (whole lots) × bid price", inputs=[shares_s, price],
             compute=lambda n, p: n * p)
    book.add("allotment.unallotable_remainder", "Shares that do not make a whole lot", unit="shares",
             formula="application shares − application shares in whole lots", inputs=[shares_t, shares_s],
             compute=lambda t, s: t - s)
    for basis, shares in ((Basis.TEMPLATE, shares_t), (Basis.STANDARD, shares_s)):
        book.add(f"allotment.application_pct_post#{basis.value}", "Application as a share of post-issue capital",
                 basis=basis, unit="percent", formula="application shares ÷ post-issue shares × 100",
                 inputs=[shares, post], compute=lambda n, total: div(n, total, "post-issue shares") * HUNDRED)
    feasible = book.add(
        "allotment.min_feasible_subscription", "Lowest QIB subscription possible with the bank's bid", unit="times",
        formula="application shares ÷ QIB portion net of anchor", inputs=[shares_s, x.qib_net_shares],
        compute=lambda n, q: div(n, q, "QIB portion"),
        note="the bank's own bid alone subscribes the QIB portion this many times (" + ASSUMPTIONS + ")",
    )
    for s in r.scenarios:
        _scenario(book, s, amount_t, price, lot, post, x.face_value, shares_s)
    _thresholds(book, rules, shares_s, price, lot, post, feasible, r)


def _fresh_at(x: CalcInputs, price: Q) -> Q:
    if x.fresh_shares.ok or not x.fresh_amount.ok:
        return x.fresh_shares
    if not price.ok:
        return missing("issue.fresh_shares@bid", "fresh issue shares at the bid price", "shares", "bid price not usable")
    value = floor_int(x.fresh_amount.amount / price.amount)
    return Q(value, "derived.fresh_shares_at_bid", "fresh issue shares at the bid price", "shares",
             note="fresh issue amount ÷ bid price, rounded down")


def _scenario(book: MetricBook, s: Decimal, amount: Q, price: Q, lot: Q, post: Q, fv: Q, shares_s: Q) -> None:
    tag = f"{plain(s)}x"
    times = const(s, f"QIB subscription {tag}", "times", ref=f"scenario.{tag}", assumed=False)
    # template: amount ÷ s, then shares, then lots rounded down for display
    amt = book.add(f"allotment.amount@{tag}#template", f"Expected allotment at {tag}", basis=Basis.TEMPLATE,
                   unit="rupee", formula="application amount ÷ subscription multiple", inputs=[amount, times],
                   compute=lambda a, t: div(a, t, "subscription multiple"))
    shares = book.add(f"allotment.shares@{tag}#template", f"Expected allotment at {tag} (shares)", basis=Basis.TEMPLATE,
                      unit="shares", formula="expected allotment ÷ bid price", inputs=[amt, price],
                      compute=lambda a, p: div(a, p, "bid price"))
    book.add(f"allotment.pct_post@{tag}#template", f"Expected allotment at {tag} as a share of post-issue capital",
             basis=Basis.TEMPLATE, unit="percent", formula="allotment shares ÷ post-issue shares × 100",
             inputs=[shares, post], compute=lambda n, total: div(n, total, "post-issue shares") * HUNDRED)
    rounded = book.add(f"allotment.shares_whole_lots@{tag}#template", f"Expected allotment at {tag} in whole lots",
                       basis=Basis.TEMPLATE, unit="shares", formula="ROUNDDOWN(allotment shares ÷ lot) × lot",
                       inputs=[shares, lot], compute=lambda n, l: whole_lots(n, l) * l)
    face = book.add(f"allotment.face_value@{tag}#template", f"Face value of the allotment at {tag}", basis=Basis.TEMPLATE,
                    unit="rupee", formula="allotment shares in whole lots × face value", inputs=[rounded, fv],
                    compute=lambda n, f: n * f)
    book.add(f"allotment.face_value_lakh@{tag}#template", f"Face value of the allotment at {tag} (Rs lakh, as shown)",
             basis=Basis.TEMPLATE, unit="lakh", formula="ROUNDDOWN(face value ÷ 1,00,000, 2)", inputs=[face],
             compute=lambda f: round_down(f / LAKH, 2))
    # standard: lot-exact application, whole application when s ≤ 1
    std = book.add(f"allotment.shares@{tag}#standard", f"Expected allotment at {tag} (shares)", basis=Basis.STANDARD,
                   unit="shares", formula="whole lots of (application shares ÷ max(subscription, 1)) × lot",
                   inputs=[shares_s, times, lot], compute=lambda n, t, l: whole_lots(n / max(t, ONE), l) * l,
                   note=ASSUMPTIONS)
    book.add(f"allotment.amount@{tag}#standard", f"Expected allotment at {tag}", basis=Basis.STANDARD, unit="rupee",
             formula="allotment shares × bid price", inputs=[std, price], compute=lambda n, p: n * p)
    book.add(f"allotment.pct_post@{tag}#standard", f"Expected allotment at {tag} as a share of post-issue capital",
             basis=Basis.STANDARD, unit="percent", formula="allotment shares ÷ post-issue shares × 100",
             inputs=[std, post], compute=lambda n, total: div(n, total, "post-issue shares") * HUNDRED)
    book.add(f"allotment.face_value@{tag}#standard", f"Face value of the allotment at {tag}", basis=Basis.STANDARD,
             unit="rupee", formula="allotment shares × face value", inputs=[std, fv], compute=lambda n, f: n * f)


def max_shares_below(limit_shares: Decimal, strict: bool) -> Decimal:
    """Largest whole number of shares that satisfies 'below' (strict) or 'at most' a share limit."""
    whole = floor_int(limit_shares)
    return whole - 1 if strict and whole == limit_shares else whole


def threshold_multiple(application: Decimal, allowed: Decimal, lot: Decimal) -> Decimal:
    """Smallest s (exclusive) with whole_lots(application ÷ s) × lot ≤ allowed; 0 when any s complies.

    whole_lots(a ÷ s) ≤ K  ⇔  a ÷ (s × lot) < K + 1  ⇔  s > a ÷ ((K + 1) × lot), with K = whole lots in `allowed`.
    """
    if allowed < 0:
        raise NotMeaningful("the limit is already used up before any allotment")
    if application <= allowed:
        return ZERO
    k = whole_lots(allowed, lot)
    return application / ((k + 1) * lot)


def _describe(s_star: Decimal, feasible: Q) -> str:
    if s_star == 0:
        return "met at any subscription level, even if the whole application is allotted"
    shown = ceil_places(s_star, 2)
    if shown == s_star:
        shown += Decimal("0.01")
    text = f"met only if QIB subscription is above {plain(s_star.quantize(Decimal('0.0001')))}x (at least {plain(shown)}x)"
    if feasible.ok and s_star < feasible.amount:
        text += (f"; the bank's own bid already makes it {plain(feasible.amount.quantize(Decimal('0.01')))}x, "
                 "so it is met unless other categories spill over to QIBs")
    return text + "; " + ASSUMPTIONS


def _thresholds(book: MetricBook, rules: AllotmentRules, app: Q, price: Q, lot: Q, post: Q, feasible: Q,
                r: ReviewerInputs) -> None:
    held = Q(r.existing_issuer_shares, "reviewer.existing_issuer_shares", "existing holding in the issuer", "shares")

    def share_rule(metric_id: str, name: str, pct: Q | None, strict: bool) -> None:
        if pct is None:
            return

        def compute(a: Decimal, n: Decimal, p: Decimal, l: Decimal, h: Decimal) -> Decimal:
            if n <= 0:
                raise CalcError("post-issue shares must be positive")
            allowed = max_shares_below(n * p / HUNDRED, strict) - h
            return threshold_multiple(a, allowed, l)

        inputs = [app, post, pct, lot, held]
        result = book.add(metric_id, name, basis=Basis.STANDARD, unit="times",
                          formula=f"smallest QIB subscription keeping the allotment {'below' if strict else 'at or below'} "
                                  f"the percentage of post-issue shares (existing holding included)",
                          inputs=inputs, compute=compute)
        _annotate(book, metric_id, result, feasible)

    share_rule("allotment.threshold.holding", "Subscription needed for the holding limit", rules.holding_max_pct,
               rules.holding_strict)
    share_rule("allotment.threshold.sast_disclosure", "Subscription needed to stay below the SAST disclosure point",
               rules.sast_disclosure_pct, True)
    share_rule("allotment.threshold.open_offer", "Subscription needed to stay below the open-offer trigger",
               rules.open_offer_pct, True)

    if rules.allotment_cap is not None:
        readings = [("alone", "this allotment alone", const(0, "existing exposure counted", "rupee",
                                                             ref="reading.alone", assumed=False))]
        if rules.existing_industry_group is not None:
            readings.append(("with_existing", "this allotment plus existing industry or group holdings",
                             rules.existing_industry_group))
        for tag, label, existing in readings:
            metric_id = f"allotment.threshold.allotment_cap#{tag}"

            def compute(a: Decimal, p: Decimal, l: Decimal, cap: Decimal, ex: Decimal) -> Decimal:
                return threshold_multiple(a, floor_int(div(cap - ex, p, "bid price")) if cap - ex >= 0 else cap - ex, l)

            result = book.add(metric_id, f"Subscription needed for the allotment cap ({label})", basis=Basis.STANDARD,
                              unit="times", formula="smallest QIB subscription keeping the allotment value within the "
                                                    "cap less the exposure counted",
                              inputs=[app, price, lot, rules.allotment_cap, existing], compute=compute)
            _annotate(book, metric_id, result, feasible)


def _annotate(book: MetricBook, metric_id: str, result: Q, feasible: Q) -> None:
    record = book.metrics[metric_id]
    if result.ok:
        note = _describe(result.amount, feasible)
        book.metrics[metric_id] = record.model_copy(update={"note": note + (f"; {record.note}" if record.note else "")})
