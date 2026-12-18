"""Investment and exposure limits: base, limit, before and after the application, utilisation and headroom.

Each limit names its own base, because they differ: net worth for the internal limits, paid-up capital and
reserves for the regulatory capital-market ceilings, capital funds for borrower limits, and for Banking
Regulation Act s.19(2) the lower of the investee's paid-up capital and the bank's own capital and reserves.
Exposure is counted on the APPLICATION (the full bid is blocked and cannot be withdrawn), as the bank does.

The largest application the bank could make is the QIB maximum bid capped by the headroom under every binding
limit, in whole lots. It is offered to the reviewer as a ceiling, never filled in as the decision.
"""

from __future__ import annotations

from decimal import Decimal

from ipo_note.calc.core import HUNDRED, ZERO, MetricBook, Q, const, div, floor_int, missing, whole_lots
from ipo_note.calc.inputs import CalcInputs
from ipo_note.config.models import BankParams, LimitRule
from ipo_note.extract.rhp_sections import name_key
from ipo_note.records import Basis

_BASES = {
    "net_worth": ("net_worth", "net worth"),
    "paid_up_capital_and_reserves": ("paid_up_capital_and_reserves", "paid-up capital and reserves"),
    "capital_funds": ("capital_funds", "capital funds"),
}
_MEASURES = {
    "mainboard_ipo_total": ("mainboard_ipo_outstanding", "mainboard IPO investments outstanding"),
    "sme_ipo_total": ("sme_ipo_outstanding", "SME IPO investments outstanding"),
    "direct_capital_market": ("direct_capital_market", "direct capital-market exposure"),
    "capital_market_all_forms": ("capital_market_all_forms", "capital-market exposure in all forms"),
}


def _bank(bank: BankParams, attr: str, label: str) -> Q:
    return Q(getattr(bank, attr), f"bank.{attr}", label, "rupee",
             note=f"authorised input as of {bank.as_of.isoformat()} ({bank.owner})")


def existing_issuer_exposure(bank: BankParams, company: str | None) -> Q:
    """Holdings already recorded against this issuer in the authorised inputs (0 when none)."""
    if company:
        key = name_key(company)
        held = [h for h in bank.exposure.holdings if name_key(h.name) == key]
        if held:
            return Q(sum((h.amount for h in held), Decimal(0)), "bank.exposure.holdings", "existing exposure to the issuer",
                     "rupee")
    return const(0, "existing exposure to the issuer", "rupee", ref="bank.exposure.holdings", assumed=False,
                 note="no holding in this issuer in the authorised inputs")


def industry_group_exposure(bank: BankParams, industry: str | None, group: str | None) -> Q | None:
    """The larger of the IPO allotments held in the issuer's industry and in its business group.

    The cap is 'in terms of allotment', so only holdings that came from IPO allotments count. Holdings with no
    industry and no group recorded cannot be placed; they are named in the note and by `untagged_ipo_holdings`.
    """
    if industry is None and group is None:
        return None
    ipo = [h for h in bank.exposure.holdings if h.kind == "equity_ipo"]
    by_industry = sum((h.amount for h in ipo if industry and h.industry
                       and name_key(h.industry) == name_key(industry)), Decimal(0))
    by_group = sum((h.amount for h in ipo if group and h.group and name_key(h.group) == name_key(group)), Decimal(0))
    note = f"industry {by_industry:f}, group {by_group:f} (rupees)"
    untagged = untagged_ipo_holdings(bank)
    if untagged:
        note += f"; {len(untagged)} IPO holding(s) have no industry or group recorded and are not counted"
    return Q(max(by_industry, by_group), "bank.exposure.holdings", "existing holdings in the issuer's industry or group",
             "rupee", note=note)


def untagged_ipo_holdings(bank: BankParams) -> list[str]:
    """IPO holdings whose industry and group are both unrecorded: they cannot be placed for the concentration cap."""
    return [h.name for h in bank.exposure.holdings if h.kind == "equity_ipo" and not h.industry and not h.group]


def compute_limits(book: MetricBook, x: CalcInputs, bank: BankParams, limits: tuple[LimitRule, ...],
                   company: str | None, price: Q) -> None:
    amount = book.q("allotment.application_amount#standard", "application amount (whole lots)")
    template_amount = _template_application(book)
    shares = book.q("allotment.application_shares#standard", "application shares (whole lots)")
    issuer = existing_issuer_exposure(bank, company)
    caps: list[tuple[str, Q]] = []

    for rule in limits:
        lid = rule.id
        pct = const(rule.pct, f"{rule.name} percentage", "percent", ref=f"policy.{lid}.pct", assumed=False)
        if rule.base == "investee_or_bank_capital":
            limit = book.add(
                f"limits.{lid}.limit", rule.name, basis=Basis.STANDARD, unit="rupee",
                formula="percentage × the lower of the investee's post-issue paid-up capital and the bank's paid-up "
                        "capital and reserves (face value of shares held)",
                inputs=[pct, book.q("issue.post_issue_capital@cap", "investee post-issue paid-up capital"),
                        _bank(bank, "paid_up_capital_and_reserves", "paid-up capital and reserves")],
                compute=lambda p, investee, own: p / HUNDRED * min(investee, own),
            )
            held_fv = const(0, "face value already held in the issuer", "rupee", ref="bank.exposure.holdings",
                            assumed=False)
            before = held_fv
            addition = book.add(f"limits.{lid}.addition", "Face value of the application", basis=Basis.STANDARD,
                                unit="rupee", formula="application shares × face value (whole application allotted)",
                                inputs=[shares, x.face_value], compute=lambda n, fv: n * fv)
        else:
            attr, label = _BASES[rule.base]
            limit = book.add(f"limits.{lid}.limit", rule.name, basis=Basis.STANDARD, unit="rupee",
                             formula=f"percentage × {label}", inputs=[pct, _bank(bank, attr, label)],
                             compute=lambda p, base: p / HUNDRED * base)
            if rule.measure in _MEASURES:
                m_attr, m_label = _MEASURES[rule.measure]
                before = Q(getattr(bank.exposure, m_attr), f"bank.exposure.{m_attr}", m_label, "rupee",
                           note=f"as of {bank.exposure.as_of.isoformat()}")
            elif rule.measure == "single_issue_application":
                before = issuer
            else:  # borrower limits: credit exposure is not part of the authorised inputs
                before = missing(f"bank.exposure.{rule.measure}", "credit exposure to the issuer or its group", "rupee",
                                 "is not in the authorised inputs (manual review)")
            addition = amount
        after = book.add(f"limits.{lid}.after", f"{rule.name}: exposure after the application", basis=Basis.STANDARD,
                         unit="rupee", formula="exposure before + application", inputs=[before, addition],
                         compute=lambda b, a: b + a)
        book.add(f"limits.{lid}.before", f"{rule.name}: exposure before the application", basis=Basis.STANDARD,
                 unit="rupee", formula="authorised input", inputs=[before], compute=lambda b: b)
        headroom = book.add(f"limits.{lid}.headroom_before", f"{rule.name}: headroom before", basis=Basis.STANDARD,
                            unit="rupee", formula="limit − exposure before", inputs=[limit, before],
                            compute=lambda l, b: l - b)
        book.add(f"limits.{lid}.headroom_after", f"{rule.name}: headroom after", basis=Basis.STANDARD, unit="rupee",
                 formula="limit − exposure after", inputs=[limit, after], compute=lambda l, a: l - a)
        if rule.base != "investee_or_bank_capital" and template_amount is not None:
            book.add(f"limits.{lid}.headroom_after#template", f"{rule.name}: headroom after (working's application)",
                     basis=Basis.TEMPLATE, unit="rupee", formula="limit − exposure before − application as entered",
                     inputs=[limit, before, template_amount], compute=lambda l, b, a: l - b - a,
                     note="the working deducts the application as entered, before rounding to whole lots")
        for when, value in (("before", before), ("after", after)):
            book.add(f"limits.{lid}.utilisation_{when}", f"{rule.name}: utilisation {when}", basis=Basis.STANDARD,
                     unit="percent", formula=f"exposure {when} ÷ limit × 100", inputs=[value, limit],
                     compute=lambda v, l: div(v, l, "limit") * HUNDRED)
        if rule.binding:
            if rule.base == "investee_or_bank_capital":
                cap_shares = book.add(f"limits.{lid}.max_application_shares", f"{rule.name}: largest application",
                                      basis=Basis.STANDARD, unit="shares",
                                      formula="headroom ÷ face value (shares)", inputs=[headroom, x.face_value],
                                      compute=lambda h, fv: floor_int(div(h, fv, "face value")) if h > 0 else ZERO)
            else:
                cap_shares = book.add(f"limits.{lid}.max_application_shares", f"{rule.name}: largest application",
                                      basis=Basis.STANDARD, unit="shares", formula="headroom ÷ bid price (shares)",
                                      inputs=[headroom, price],
                                      compute=lambda h, p: floor_int(div(h, p, "bid price")) if h > 0 else ZERO)
            caps.append((rule.name, cap_shares))

    _max_application(book, x, price, caps)
    book.check("limits.direct_within_all_forms",
               "Direct capital-market exposure cannot exceed capital-market exposure in all forms on the same basis",
               _bank_exposure(bank, "capital_market_all_forms", "capital-market exposure in all forms"),
               _bank_exposure(bank, "direct_capital_market", "direct capital-market exposure"),
               at_most=True, severity="major",
               note="if it does, the two figures are on different dates or bases: manual review before relying on either")


def _template_application(book: MetricBook) -> Q | None:
    """The application as the reviewer entered it, before it is made lot-exact (the working uses this)."""
    if "allotment.application_amount#template" in book.metrics:
        return book.q("allotment.application_amount#template", "application as entered")
    record = book.metrics.get("allotment.application_shares#template")
    if record is None:
        return None
    entered = [i.value for i in record.inputs if i.ref == "reviewer.application_amount" and isinstance(i.value, Decimal)]
    return Q(entered[0], "reviewer.application_amount", "application as entered", "rupee") if entered else None


def _bank_exposure(bank: BankParams, attr: str, label: str) -> Q:
    return Q(getattr(bank.exposure, attr), f"bank.exposure.{attr}", label, "rupee")


def _max_application(book: MetricBook, x: CalcInputs, price: Q, caps: list[tuple[str, Q]]) -> None:
    qib = book.q("allotment.max_bid_shares#standard", "maximum QIB bid (shares)")
    inputs = [qib, x.lot_size] + [q.renamed(f"largest application under {name}") for name, q in caps]
    names = ["maximum QIB bid"] + [name for name, _ in caps]

    def smallest(qib_shares: Decimal, lot: Decimal, *limit_shares: Decimal) -> Decimal:
        return whole_lots(min((qib_shares, *limit_shares)), lot) * lot

    shares = book.add("limits.max_application_shares", "Largest application allowed (shares)", basis=Basis.STANDARD,
                      unit="shares", formula="whole lots of the smallest of the QIB maximum bid and every binding "
                                             "limit's headroom", inputs=inputs, compute=smallest)
    if shares.ok:
        values = [q.amount for q in [qib] + [q for _, q in caps]]
        binding = names[values.index(min(values))]
        record = book.metrics["limits.max_application_shares"]
        book.metrics["limits.max_application_shares"] = record.model_copy(
            update={"note": f"binding constraint: {binding}" + (f"; {record.note}" if record.note else "")})
    book.add("limits.max_application_amount", "Largest application allowed (amount)", basis=Basis.STANDARD,
             unit="rupee", formula="largest application (shares) × bid price", inputs=[shares, price],
             compute=lambda n, p: n * p, note="a ceiling for the reviewer, not a recommendation")
