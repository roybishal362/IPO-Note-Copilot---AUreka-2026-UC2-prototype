"""Inputs of the calculation engine: sourced facts, reviewer entries and the template's own conventions.

Three kinds of input, kept apart so the reviewer can see which is which:
- facts from the documents (CalcInputs), each with the record it came from;
- reviewer entries (ReviewerInputs): the application, market indicators and treasury rates. The system never
  invents them. An empty entry leaves the dependent metrics "not computed";
- template conventions (TemplateConventions): constants the bank's working uses (QIB 50%, anchor 60% of QIB,
  95% placed in deposits, a 2-day current-account period, the scenario list). They are used only for the
  template-parity basis and are always marked as assumed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ipo_note.calc.core import Q, const, missing
from ipo_note.extract.rhp_sections import name_key
from ipo_note.verify.facts import FactSet

_FY = re.compile(r"^FY(\d{4})$")
_STUB = re.compile(r"^(?:(\d{1,2})M|stub) to (\d{4}-\d{2}-\d{2})$")
_AS_AT = re.compile(r"^as at (\d{4}-\d{2}-\d{2})$")


@dataclass(frozen=True, order=True)
class PeriodLabel:
    """A parsed period label: 'FY2026' (12 months to March 31), '3M to 2026-06-30', 'as at 2026-06-30'."""

    end: date
    months: int | None
    label: str = field(compare=False)

    @property
    def fiscal_year(self) -> bool:
        return self.months == 12 and (self.end.month, self.end.day) == (3, 31)

    @property
    def stub(self) -> bool:
        return not self.fiscal_year and self.months is not None

    @classmethod
    def parse(cls, label: str) -> PeriodLabel | None:
        if m := _FY.match(label):
            return cls(date(int(m.group(1)), 3, 31), 12, label)
        if m := _STUB.match(label):
            return cls(date.fromisoformat(m.group(2)), int(m.group(1)) if m.group(1) else None, label)
        if m := _AS_AT.match(label):
            return cls(date.fromisoformat(m.group(1)), None, label)
        return None


@dataclass(frozen=True)
class Peer:
    name: str
    is_issuer: bool
    pe: Q
    price: Q
    eps_diluted: Q
    revenue: Q


@dataclass(frozen=True)
class AnchorLine:
    """One line of the anchor allocation table: who was allocated how many shares, and which of the letter's own tables
    (mutual funds, life insurers) repeats it. Lines are grouped into investors in calc/anchor.py."""

    serial: int
    name: str
    letter_category: str  # mutual_fund | insurance | other
    shares: Q
    printed_amount: Q


@dataclass(frozen=True)
class CalcInputs:
    """Sourced facts. Every Q carries the record it came from; None values say why they are unusable."""

    company: str | None
    board: str | None
    price_floor: Q
    price_cap: Q
    employee_discount: Q
    face_value: Q
    lot_size: Q
    fresh_shares: Q
    fresh_amount: Q
    ofs_shares: Q
    employee_shares: Q
    shareholder_shares: Q
    pre_issue_shares: Q
    post_issue_shares_stated: Q
    qib_net_shares: Q
    anchor_shares: Q
    anchor_price: Q
    nib_shares: Q
    nib_big_shares: Q
    nib_small_shares: Q
    retail_shares: Q
    net_offer_shares_stated: Q
    max_bid_qty_qib: Q
    max_bid_value_qib: Q
    promoter_pre_shares: Q
    promoter_ofs_shares: Q
    promoter_pre_pct_stated: Q
    periodic: Mapping[str, Mapping[str, Q]] = field(default_factory=dict)
    peers: tuple[Peer, ...] = ()
    industry_pe: Mapping[str, Q] = field(default_factory=dict)
    anchor_lines: tuple[AnchorLine, ...] = ()
    anchor_stated: Mapping[str, Q] = field(default_factory=dict)  # what the letter says about its own tables

    def series(self, field_id: str) -> dict[PeriodLabel, Q]:
        """A periodic input ordered oldest first, with labels parsed; unparseable labels are left out."""
        out: dict[PeriodLabel, Q] = {}
        for label, q in self.periodic.get(field_id, {}).items():
            parsed = PeriodLabel.parse(label)
            if parsed is not None:
                out[parsed] = q
        return dict(sorted(out.items()))

    def fiscal_years(self, field_id: str) -> dict[PeriodLabel, Q]:
        return {p: q for p, q in self.series(field_id).items() if p.fiscal_year}

    def latest_fiscal_year(self, field_id: str) -> tuple[PeriodLabel, Q] | None:
        """The latest full fiscal year with a usable value (stub periods are never taken for a year)."""
        usable = [(p, q) for p, q in self.fiscal_years(field_id).items() if q.ok]
        return usable[-1] if usable else None


@dataclass(frozen=True)
class ReviewerInputs:
    """Entries only a person can make. Amounts in rupees, rates in per cent a year."""

    application_amount: Decimal | None = None
    application_shares: Decimal | None = None
    bid_price: Decimal | None = None  # defaults to the cap of the band
    gmp: Decimal | None = None  # grey-market premium per share, an unregulated indicator
    gmp_source: str | None = None
    treps_rate_pct: Decimal | None = None  # cost of borrowing through TREPS
    fd_rate_pct: Decimal | None = None  # deposit rate earned on the placed portion
    days_blocked: Decimal | None = None  # days the application money is blocked
    fd_placement_pct: Decimal | None = None  # share of the application placed in deposits
    existing_issuer_shares: Decimal = Decimal(0)  # shares of this issuer the bank already holds
    issuer_industry: str | None = None
    issuer_group: str | None = None
    template_net_worth: Decimal | None = None  # net worth the reference working uses for its P/B, with a source
    template_net_worth_source: str | None = None
    tech_led: bool | None = None
    # (investor key, "domestic" | "foreign"): the reviewer's decision for an anchor investor whose name does not say
    anchor_origin: tuple[tuple[str, str], ...] = ()
    scenarios: tuple[Decimal, ...] = tuple(Decimal(s) for s in (10, 25, 50, 75, 100, 150, 200))

    def __post_init__(self) -> None:
        for key, origin in self.anchor_origin:
            if origin not in ("domestic", "foreign"):
                raise ValueError(f"anchor investor {key!r}: the origin must be 'domestic' or 'foreign', not {origin!r}")

    def q(self, name: str, label: str, unit: str | None = None) -> Q:
        value = getattr(self, name)
        if value is None:
            return missing(f"reviewer.{name}", label, unit, note="not entered by the reviewer")
        return Q(Decimal(value), f"reviewer.{name}", label, unit)


@dataclass(frozen=True)
class TemplateConventions:
    """Constants of the bank's working, used for the template-parity basis only (always marked assumed)."""

    qib_share_pct: Decimal = Decimal(50)  # QIB portion of the net offer (Regulation 6(1)); 6(2) issues use 75
    anchor_share_of_qib_pct: Decimal = Decimal(60)  # anchor portion as a share of the QIB portion
    fd_placement_pct: Decimal = Decimal(95)  # the working's label says 90% but its formula uses 95%
    current_account_days: Decimal = Decimal(2)  # fixed in the working, whatever the days blocked
    annualise_months: Decimal = Decimal(12)

    def q(self, name: str, label: str, unit: str | None = None) -> Q:
        return const(getattr(self, name), label, unit, ref=f"template.{name}",
                     note="convention of the bank's working")


# ---------------------------------------------------------------------------------------- from the facts

_PERIODIC = {
    "rhp.revenue": ("revenue from operations", "rupee"),
    "rhp.total_income": ("total income", "rupee"),
    "rhp.pat": ("restated profit after tax", "rupee"),
    "rhp.net_worth": ("net worth (total equity)", "rupee"),
    "rhp.equity_share_capital": ("equity share capital", "rupee"),
    "rhp.ebitda": ("EBITDA", "rupee"),
    "rhp.eps_basic": ("basic EPS", "rupee_per_share"),
    "rhp.eps_diluted": ("diluted EPS", "rupee_per_share"),
    "rhp.nav_per_share": ("NAV per share", "rupee_per_share"),
    "rhp.ronw": ("RoNW as stated", "percent"),
    "rhp.pat_margin": ("PAT margin as stated", "percent"),
    "rhp.ebitda_margin": ("EBITDA margin as stated", "percent"),
    "rhp.revenue_growth": ("revenue growth as stated", "percent"),
    "rhp.total_assets": ("total assets", "rupee"),
    "rhp.total_liabilities": ("total liabilities", "rupee"),
    "rhp.borrowings_long_term": ("long-term borrowings", "rupee"),
    "rhp.borrowings_short_term": ("short-term borrowings", "rupee"),
    "rhp.cash_and_bank": ("cash and bank balances", "rupee"),
    "rhp.other_bank_balances": ("other bank balances", "rupee"),
    "rhp.inventories": ("inventories", "rupee"),
    "rhp.trade_receivables": ("trade receivables", "rupee"),
    "rhp.finance_costs": ("finance costs", "rupee"),
    "rhp.pbt": ("restated profit before tax", "rupee"),
    "rhp.cfo": ("net cash from operating activities", "rupee"),
    "rhp.cfi": ("net cash from investing activities", "rupee"),
    "rhp.cff": ("net cash from financing activities", "rupee"),
    "rhp.net_change_in_cash": ("net change in cash", "rupee"),
    "rhp.cash_opening": ("cash at the beginning of the period", "rupee"),
    "rhp.cash_closing": ("cash at the end of the period", "rupee"),
    "rhp.contingent_liabilities": ("contingent liabilities not provided for", "rupee"),
}
_ISSUER_ROWS = {"our company", "the company"}


def _peers(facts: FactSet, company: str | None) -> tuple[Peer, ...]:
    pe_rows = facts.by_row("rhp.peers.pe")
    names = list(dict.fromkeys(list(pe_rows) + list(facts.by_row("rhp.peers.price"))))
    company_key = name_key(company) if company else None
    peers = []
    for name in names:
        issuer = name_key(name) in _ISSUER_ROWS or (company_key is not None and name_key(name) == company_key)
        peers.append(Peer(
            name=name,
            is_issuer=issuer,
            pe=facts.q(f"rhp.peers.pe#{name}", f"P/E of {name}", "multiple"),
            price=facts.q(f"rhp.peers.price#{name}", f"price of {name}", "rupee_per_share"),
            eps_diluted=facts.q(f"rhp.peers.eps_diluted#{name}", f"diluted EPS of {name}", "rupee_per_share"),
            revenue=facts.q(f"rhp.peers.revenue#{name}", f"revenue of {name}", "rupee"),
        ))
    return tuple(peers)


_ANCHOR_LABEL = re.compile(r"^(\d+)\.\s+(.*)$", re.DOTALL)
_ANCHOR_STATED = {
    "mf_shares": ("anchor.mf_shares", "shares to mutual funds, as the letter states", "shares"),
    "mf_pct": ("anchor.mf_pct", "mutual-fund share of the book, as the letter states", "percent"),
    "mf_count": ("anchor.mf_count", "mutual funds, as the letter states", "count"),
    "mf_schemes": ("anchor.mf_schemes", "mutual-fund schemes, as the letter states", "count"),
    "insurance_shares": ("anchor.insurance_shares", "shares to insurers, as the letter states", "shares"),
    "insurance_pct": ("anchor.insurance_pct", "insurer share of the book, as the letter states", "percent"),
    "insurance_count": ("anchor.insurance_count", "insurers, as the letter states", "count"),
    "insurance_schemes": ("anchor.insurance_schemes", "insurer schemes, as the letter states", "count"),
}


def _anchor_lines(facts: FactSet) -> tuple[AnchorLine, ...]:
    categories = facts.by_row("anchor.allocation_rows.category")
    lines: list[AnchorLine] = []
    for label in facts.by_row("anchor.allocation_rows.shares"):
        parsed = _ANCHOR_LABEL.match(label)
        serial, name = (int(parsed.group(1)), parsed.group(2)) if parsed else (len(lines) + 1, label)
        category = categories.get(label)
        kind = str(category.value) if category is not None and category.usable else "other"
        lines.append(AnchorLine(
            serial=serial, name=name, letter_category=kind if kind in ("mutual_fund", "insurance") else "other",
            shares=facts.q(f"anchor.allocation_rows.shares#{label}", f"shares allocated to {name}", "shares"),
            printed_amount=facts.q(f"anchor.allocation_rows.amount#{label}", f"amount allocated to {name}", "rupee")))
    return tuple(sorted(lines, key=lambda line: line.serial))


def inputs_from_facts(facts: FactSet) -> CalcInputs:
    q = facts.q
    company = facts.text("rhp.company_name")
    board = facts.text("issue.board")
    periodic = {
        field_id: {label: q(f"{field_id}@{label}", f"{name} {label}", unit) for label in facts.by_period(field_id)}
        for field_id, (name, unit) in _PERIODIC.items()
    }
    shareholder = facts.get("rhp.shareholder_reservation_shares")
    return CalcInputs(
        company=company,
        board=board,
        price_floor=q("issue.price_band_low", "price band floor", "rupee_per_share"),
        price_cap=q("issue.price_band_high", "price band cap", "rupee_per_share"),
        employee_discount=_employee_discount(facts),
        face_value=q("rhp.face_value", "face value", "rupee_per_share"),
        lot_size=q("issue.lot_size", "bid lot", "shares"),
        fresh_shares=q("rhp.fresh_issue_shares", "fresh issue shares", "shares"),
        fresh_amount=q("rhp.fresh_issue_amount", "fresh issue amount", "rupee"),
        ofs_shares=q("rhp.ofs_shares", "offer-for-sale shares", "shares"),
        employee_shares=_zero_if_absent(facts, "rhp.employee_reservation_shares", "employee reservation shares"),
        shareholder_shares=(q("rhp.shareholder_reservation_shares", "shareholder reservation shares", "shares")
                            if shareholder is not None else
                            const(0, "shareholder reservation shares", "shares", ref="assumed.shareholder_reservation",
                                  note="no shareholder reservation found in the sources")),
        pre_issue_shares=q("rhp.pre_issue_shares", "pre-issue shares", "shares"),
        post_issue_shares_stated=q("rhp.post_issue_shares", "post-issue shares as stated", "shares"),
        qib_net_shares=q("category.qib_net_shares", "QIB portion net of anchor", "shares"),
        anchor_shares=q("anchor.total_shares", "anchor allocation", "shares"),
        anchor_price=q("anchor.price", "anchor allocation price", "rupee_per_share"),
        nib_shares=q("category.nib_total_shares", "NIB portion", "shares"),
        nib_big_shares=q("category.nib_big_shares", "NIB above Rs 10 lakh", "shares"),
        nib_small_shares=q("category.nib_small_shares", "NIB up to Rs 10 lakh", "shares"),
        retail_shares=q("category.retail_shares", "retail portion", "shares"),
        net_offer_shares_stated=q("category.net_offer_shares", "net offer as stated", "shares"),
        max_bid_qty_qib=q("issue.max_bid_qty_qib", "maximum QIB bid quantity", "shares"),
        max_bid_value_qib=q("issue.max_bid_value_qib", "maximum QIB bid value", "rupee"),
        promoter_pre_shares=q("rhp.promoter_group_pre_shares", "promoter and promoter-group shares before the offer", "shares"),
        promoter_ofs_shares=q("rhp.promoter_group_ofs_shares", "shares offered by promoters and the promoter group", "shares"),
        promoter_pre_pct_stated=q("rhp.promoter_pre_issue_pct", "promoter holding before the offer as stated", "percent"),
        periodic=periodic,
        peers=_peers(facts, company),
        industry_pe={k: q(f"rhp.industry_pe_{k}", f"industry P/E ({k}) as stated", "multiple")
                     for k in ("highest", "lowest", "average")},
        anchor_lines=_anchor_lines(facts),
        anchor_stated={key: q(field_id, name, unit) for key, (field_id, name, unit) in _ANCHOR_STATED.items()},
    )


def _employee_discount(facts: FactSet) -> Q:
    """No discount found is read as no discount, and marked assumed so the reviewer sees it."""
    fact = facts.get("issue.employee_discount")
    if fact is None or not fact.usable:
        employees = facts.get("rhp.employee_reservation_shares")
        note = "no employee discount found in the sources; computed without one"
        if employees is None or not employees.usable or employees.value == 0:
            note = "no employee reservation or discount in the sources"
        return const(0, "employee discount", "rupee_per_share", ref="assumed.employee_discount", note=note)
    return facts.q("issue.employee_discount", "employee discount", "rupee_per_share")


def _zero_if_absent(facts: FactSet, key: str, name: str) -> Q:
    fact = facts.get(key)
    if fact is None:
        return const(0, name, "shares", ref=f"assumed.{key}", note="no reservation found in the sources")
    return facts.q(key, name, "shares")
