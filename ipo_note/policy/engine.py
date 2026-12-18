"""The policy engine: every rule of the investment policy, tested against the facts and the calculations.

Principles (design v3):
- Nothing is invented. A rule the policy does not state is listed as "Not in the policy"; a rule the documents
  cannot settle goes to manual review with the reason; an automated result is never overridden by a person.
- Wording that admits more than one reading is evaluated under each reading (design v3 §5). Readings that agree
  settle the rule. Readings that disagree send it to manual review ("depends on ..."), unless a reviewer adopted
  the bank's reading of that rule at gate G0; then the adopted reading sets the status and the others stay shown.
  The profile lists the bank's established reading (its working and IC note) first, as the G0 proposal.
- Results that depend on the future (the final issue price, the QIB subscription) are Conditional, with the
  exact condition, never Compliant on an assumed scenario.
- Gate G0: until a reviewer confirms the policy version, every conclusion is Blocked (the engine's own result
  stays visible as provisional).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from ipo_note.calc.core import CRORE, HUNDRED, plain
from ipo_note.calc.engine import CalcResult
from ipo_note.calc.inputs import CalcInputs, ReviewerInputs
from ipo_note.calc.allotment import ASSUMPTIONS
from ipo_note.calc.limits import untagged_ipo_holdings
from ipo_note.config.models import (
    AllotmentCapTest,
    ApprovalRoute,
    BankParams,
    Board,
    ExchangeTest,
    FinancialSectorTest,
    FreeFloatTest,
    HoldingTest,
    LimitRule,
    LimitTest,
    ManualTest,
    MetricMinTest,
    PolicyConfig,
    PolicyTest,
    ProfitYearsTest,
    RatingTest,
    SastTest,
    StopLossTest,
    TrackRecordTest,
)
from ipo_note.extract.rhp_sections import name_key
from ipo_note.policy.ratings import ParsedRating, assess, parse_rating, weakest
from ipo_note.records import (
    ComplianceStatus,
    ComplianceSummary,
    ComplianceTestRecord,
    MetricStatus,
    PolicyConfirmation,
    Reading,
    ReviewerDecision,
)
from ipo_note.verify.facts import FactSet

S = ComplianceStatus
BORDERLINE_PCT = Decimal(5)  # a result within 5% of its threshold is flagged borderline (a note, not a status)


class PolicyError(ValueError):
    """A reviewer decision or confirmation that the engine must refuse."""


@dataclass(frozen=True)
class PolicyContext:
    as_of: date  # the issue opening date (else the offer document's date): the date the rules are tested at
    as_of_basis: str = "issue opening date"
    confirmation: PolicyConfirmation | None = None
    decisions: Mapping[str, ReviewerDecision] = field(default_factory=dict)
    notes: Mapping[str, str] = field(default_factory=dict)  # reviewer notes on any rule; they never change a status
    bank_params_age_days: int | None = None
    bank_params_max_age_days: int = 95


@dataclass
class ComplianceResult:
    tests: tuple[ComplianceTestRecord, ...]
    summary: ComplianceSummary

    def get(self, test_id: str) -> ComplianceTestRecord:
        for test in self.tests:
            if test.test_id == test_id:
                return test
        raise KeyError(test_id)

    def with_status(self, status: ComplianceStatus) -> list[ComplianceTestRecord]:
        return [t for t in self.tests if t.status is status]


# ------------------------------------------------------------------------------------------------ format


def indian(n: Decimal | int) -> str:
    """Whole number with Indian digit grouping: 8499981 → 84,99,981."""
    value = int(n)
    sign, digits = ("-" if value < 0 else ""), str(abs(value))
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join(groups) + "," + tail


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def crore(value: Decimal) -> str:
    return f"₹{_q2(value / CRORE):,} crore"


def rupees(value: Decimal) -> str:
    return f"₹{_q2(value):,}"


def pct(value: Decimal) -> str:
    return f"{_q2(value)}%"


def times(value: Decimal) -> str:
    return f"{_q2(value)}×"


# ------------------------------------------------------------------------------------------------ helpers


@dataclass(frozen=True)
class _Settled:
    status: ComplianceStatus
    sensitive: bool  # the readings disagree
    chosen: Reading | None  # the reading that sets the status; None when the result depends on the reading
    readings: tuple[Reading, ...]
    note: str | None


def _conclusion(r: Reading) -> tuple[ComplianceStatus, str | None]:
    """Readings agree only on the same status and, when conditional, the same condition."""
    return r.status, (r.actual if r.status is S.CONDITIONAL else None)


def _lc(label: str) -> str:
    """'Shares offered ÷ post-issue shares (the IC note's label)' → 'shares offered ÷ … (the IC note's label)'."""
    return label if label[:2].isupper() else label[:1].lower() + label[1:]


def _detail(r: Reading) -> str:
    shown = ": ".join(p for p in (r.actual, r.note) if p)
    return f" ({shown})" if shown else ""


def _settle(test_id: str, what: str, readings: list[Reading], ctx: PolicyContext) -> _Settled:
    """Agreeing readings settle a rule; disagreeing ones need the bank's reading, adopted at G0, or a person."""
    if len({_conclusion(r) for r in readings}) == 1:
        marked = tuple(r.model_copy(update={"primary": i == 0}) for i, r in enumerate(readings))
        return _Settled(readings[0].status, False, marked[0], marked, None)
    adopted = ctx.confirmation.readings.get(test_id) if ctx.confirmation is not None else None
    if adopted is not None:
        if adopted not in {r.definition for r in readings}:
            raise PolicyError(f"{test_id}: the reading adopted at G0 ('{adopted}') is not one of "
                              + ", ".join(r.definition for r in readings))
        marked = tuple(r.model_copy(update={"primary": r.definition == adopted}) for r in readings)
        chosen = next(r for r in marked if r.primary)
        others = "; ".join(f"read as '{_lc(r.label)}' it would be {r.status.label.lower()}{_detail(r)}"
                           for r in marked if _conclusion(r) != _conclusion(chosen))
        return _Settled(chosen.status, True, chosen, marked,
                        f"on the bank's reading adopted at gate G0 ('{_lc(chosen.label)}'); {others}")
    marked = tuple(r.model_copy(update={"primary": False}) for r in readings)
    parts = "; ".join(f"{r.status.label.lower()} if read as '{_lc(r.label)}'{_detail(r)}" for r in marked)
    return _Settled(S.MANUAL_REVIEW, True, None, marked,
                    f"depends on {what}: {parts}; adopt the bank's reading at gate G0 or decide it here")


def _across(statuses: list[ComplianceStatus]) -> ComplianceStatus:
    """One reading evaluated at several price points: mixed results depend on the final price."""
    found = set(statuses)
    if S.MANUAL_REVIEW in found:
        return S.MANUAL_REVIEW
    if found == {S.COMPLIANT}:
        return S.COMPLIANT
    if found == {S.BREACHED}:
        return S.BREACHED
    return S.CONDITIONAL


def _borderline(value: Decimal, threshold: Decimal) -> bool:
    if threshold == 0:
        return False
    return abs(value - threshold) / abs(threshold) * HUNDRED < BORDERLINE_PCT


def _reason(calc: CalcResult, metric_id: str) -> str:
    record = calc.metrics.get(metric_id)
    if record is None:
        return f"{metric_id} was not computed"
    return record.note or f"{metric_id} is {record.status.value.replace('_', ' ')}"


def _metric(calc: CalcResult, metric_id: str) -> Decimal | None:
    return calc.value(metric_id)


def _base(test, **kw) -> dict:  # type: ignore[no-untyped-def]
    return {"test_id": test.id, "title": test.title, "kind": test.kind, "clause": test.clause,
            "section": test.section, "page": test.page, "severity": test.severity, **kw}


def _record(**kw) -> ComplianceTestRecord:  # type: ignore[no-untyped-def]
    kw.setdefault("computed", kw["status"])
    return ComplianceTestRecord(**kw)


# ------------------------------------------------------------------------------------------------ rules


_RATING_LABELS = {"bank_facilities": "Rating of the issuer's long-term bank facilities",
                  "issuer": "Issuer rating (a rating of the company itself)"}
_RATING_FACTS = {"bank_facilities": "rating.long_term_bank_facilities", "issuer": "rating.issuer"}


@dataclass(frozen=True)
class _Rated:
    rating: ParsedRating
    ref: str
    rated_on: date | None
    company: str | None


def _company_key(name: str) -> str:
    key = name_key(name)
    return re.sub(r"\s+(?:private\s+)?(?:limited|ltd|pvt ltd|pvt)$", "", key).strip()


def _ratings(facts: FactSet | None, definition: str) -> list[_Rated]:
    """Every rating of one kind, each with the date and rated company of its own agency's rationale."""
    if facts is None:
        return []
    key = _RATING_FACTS[definition]
    found: list[tuple[str, str, str | None]] = []
    single = facts.get(key)
    if single is not None and single.usable and isinstance(single.value, str):
        found.append((single.value, key, None))
    for row, fact in facts.by_row(key).items():
        if fact.usable and isinstance(fact.value, str):
            found.append((fact.value, f"{key}#{row}", row))
    out = []
    for text, ref, agency in found:
        parsed = parse_rating(text)
        if parsed is None:
            continue
        dated = facts.get(f"rating.date#{agency}") if agency else facts.get("rating.date")
        named = facts.get(f"rating.company#{agency}") if agency else facts.get("rating.company")
        out.append(_Rated(parsed, ref,
                          dated.value if dated is not None and dated.usable and isinstance(dated.value, date) else None,
                          named.value if named is not None and named.usable and isinstance(named.value, str) else None))
    return out


def _rating(test: RatingTest, facts: FactSet | None, ctx: PolicyContext, company: str | None) -> ComplianceTestRecord:
    readings: list[Reading] = []
    evidence: list[str] = []
    for i, definition in enumerate(test.definitions):
        found = _ratings(facts, definition)
        evidence += [r.ref for r in found]
        chosen_rating = weakest([r.rating for r in found])
        if chosen_rating is None:
            other = [d for d in _RATING_FACTS if d != definition and _ratings(facts, d)]
            note = ("no rating of this kind was found in the documents"
                    + (f"; a {_RATING_LABELS[other[0]].lower()} exists" if other else ""))
            readings.append(Reading(definition=definition, label=_RATING_LABELS[definition], status=S.MANUAL_REVIEW,
                                    note=note, primary=i == 0))
            continue
        chosen = next(r for r in found if r.rating is chosen_rating)
        status, why = assess(chosen.rating, test.min_rating, test.outlooks, rated_on=chosen.rated_on,
                             as_of=ctx.as_of, max_age_days=test.max_age_days)
        if company and chosen.company and _company_key(company) != _company_key(chosen.company):
            status = max(status, S.MANUAL_REVIEW, key=lambda s: s.rank)
            why = f"the rationale rates {chosen.company}, not {company}; {why}"
        elif chosen.company is None:
            why += "; the rated company's name was not found in the rationale"
        if len(found) > 1:
            why += f"; the lowest of {len(found)} ratings is used"
        evidence += [f"rating.date#{chosen.ref.split('#')[1]}"] if "#" in chosen.ref else ["rating.date"]
        readings.append(Reading(definition=definition, label=_RATING_LABELS[definition], actual=chosen.rating.shown,
                                status=status, note=why, primary=i == 0))
    s = _settle(test.id, "which rating the policy means (the bank facilities' or an issuer rating)", readings, ctx)
    shown = s.chosen or readings[0]
    note = "; ".join(n for n in (s.chosen.note if s.chosen else None, s.note) if n)
    return _record(**_base(test, threshold=f"{test.min_rating} or above, {' or '.join(test.outlooks)} outlook",
                           actual=shown.actual, status=s.status, readings=s.readings, sensitive=s.sensitive,
                           evidence=tuple(dict.fromkeys(evidence)), note=note))


def _breakeven_price(minimum: Decimal, calc: CalcResult, x: CalcInputs) -> Decimal | None:
    """Lowest issue price at which the post-issue market capitalisation reaches the minimum."""
    floor_shares = _metric(calc, "issue.post_issue_shares@floor")
    cap_shares = _metric(calc, "issue.post_issue_shares@cap")
    if floor_shares is not None and floor_shares == cap_shares and floor_shares > 0:
        return minimum / floor_shares  # shares fixed: mcap = price × shares
    pre, fresh = x.pre_issue_shares.value, x.fresh_amount.value
    if x.pre_issue_shares.ok and x.fresh_amount.ok and pre is not None and fresh is not None and pre > 0:
        return (minimum - fresh) / pre  # fresh issue by amount
    return None


def _metric_min(test: MetricMinTest, calc: CalcResult, x: CalcInputs) -> ComplianceTestRecord:
    minimum = test.min_value * test.unit.multiplier
    statuses, parts, readings, borderline = [], [], [], False
    for point in test.evaluate_at:
        metric_id = f"valuation.market_cap@{point}"
        value = _metric(calc, metric_id)
        if value is None:
            status, actual = S.MANUAL_REVIEW, None
            note = _reason(calc, metric_id)
        else:
            status = S.COMPLIANT if value >= minimum else S.BREACHED
            actual, note = crore(value), None
            borderline |= _borderline(value, minimum)
            parts.append(f"{crore(value)} at the {point}")
        statuses.append(status)
        readings.append(Reading(definition=point, label=f"At the {point} of the price band", actual=actual,
                                value=value, status=status, note=note, primary=point == test.evaluate_at[-1]))
    status = _across(statuses)
    condition = None
    if status is S.CONDITIONAL:
        price = _breakeven_price(minimum, calc, x)
        condition = ("the final issue price is at least "
                     + (rupees(price.quantize(Decimal("0.01"), rounding=ROUND_CEILING)) if price else "the level that "
                        "keeps the market capitalisation at the minimum"))
    note = None
    if status is S.MANUAL_REVIEW:
        note = "; ".join(r.note for r in readings if r.note)
    return _record(**_base(test, threshold=f"at least {crore(minimum)}", actual=", ".join(parts) or None,
                           status=status, readings=tuple(readings), condition=condition, borderline=borderline,
                           evidence=tuple(f"valuation.market_cap@{p}" for p in test.evaluate_at), note=note))


def _profit_years(test: ProfitYearsTest, x: CalcInputs, r: ReviewerInputs) -> ComplianceTestRecord:
    years = list(x.fiscal_years("rhp.pat").items())  # oldest first
    evidence = tuple(f"rhp.pat@{p.label}" for p, _ in years)

    def check(n: int) -> tuple[ComplianceStatus, str]:
        if len(years) < n:
            return S.MANUAL_REVIEW, f"only {len(years)} fiscal year(s) of results in the documents; {n} needed"
        last = years[-n:]
        gaps = [b.end.year - a.end.year for (a, _), (b, _) in zip(last, last[1:])]
        if any(g != 1 for g in gaps):
            return S.MANUAL_REVIEW, "the fiscal years in the documents are not consecutive"
        unusable = [p.label for p, q in last if not q.ok]
        if unusable:
            return S.MANUAL_REVIEW, f"profit after tax not available for {', '.join(unusable)}"
        losses = [f"{p.label} ({crore(v)})" for p, q in last if (v := q.value) is not None and v <= 0]
        if losses:
            return S.BREACHED, f"not profitable in {', '.join(losses)}"
        return S.COMPLIANT, "profit after tax above zero in " + ", ".join(p.label for p, _ in last)

    general_status, general_note = check(test.years)
    readings = [Reading(definition="general", label=f"Profitable in each of the last {test.years} years",
                        status=general_status, note=general_note, primary=r.tech_led is not True)]
    if test.tech_led_years is not None:
        tech_status, tech_note = check(test.tech_led_years)
        readings.append(Reading(definition="tech_led", label=f"Technology-led: profitable in each of the last "
                                                             f"{test.tech_led_years} years",
                                status=tech_status, note=tech_note, primary=r.tech_led is True))
    status = next(rd.status for rd in readings if rd.primary)
    note = next(rd.note or "" for rd in readings if rd.primary)
    if r.tech_led is None and test.tech_led_years is not None and general_status is S.BREACHED \
            and readings[1].status is S.COMPLIANT:
        status = S.MANUAL_REVIEW
        note = (f"{general_note}; it meets the {test.tech_led_years}-year rule for technology-led companies, so the "
                "result depends on whether the reviewer classes the company as technology-led")
    stub = [(p, v) for p, q in x.series("rhp.pat").items() if p.stub and q.ok and (v := q.value) is not None
            and v <= 0]
    if stub:
        note += f"; the latest stub period ({stub[-1][0].label}) shows a loss of {crore(-stub[-1][1])}"
    basis = "restated consolidated profit after tax as printed in the offer document"
    years_needed = test.tech_led_years if r.tech_led and test.tech_led_years else test.years
    return _record(**_base(test, threshold=f"profit in each of the last {years_needed} fiscal years"
                                           + (f" ({test.tech_led_years} if technology-led)"
                                              if test.tech_led_years and not r.tech_led else ""),
                           actual=note.split(";")[0], status=status, readings=tuple(readings),
                           evidence=evidence, note=f"{note}; basis: {basis}"))


_FLOAT_READINGS: dict[str, tuple[str, Callable[[str], str] | None, str]] = {
    "template": ("Shares offered ÷ pre-issue shares (the bank's working)", None, "holding.free_float#template"),
    "offer_post": ("Shares offered ÷ post-issue shares (the IC note's label)",
                   lambda p: f"holding.offer_pct_post@{p}#standard", ""),
    "tradable": ("Shares not locked in at listing ÷ post-issue shares (the policy's words)",
                 lambda p: f"holding.free_float_tradable@{p}#standard", ""),
    "public_holding": ("Non-promoter holding after the offer", lambda p: f"holding.public_post_pct@{p}#standard", ""),
}


def _free_float(test: FreeFloatTest, calc: CalcResult, ctx: PolicyContext) -> ComplianceTestRecord:
    readings: list[Reading] = []
    evidence: list[str] = []
    near: dict[str, bool] = {}
    for i, definition in enumerate(test.definitions):
        label, at_price, fixed = _FLOAT_READINGS[definition]
        ids = [fixed] if at_price is None else [at_price(p) for p in ("floor", "cap")]
        evidence += ids
        statuses: list[ComplianceStatus] = []
        display: list[str] = []
        notes: list[str] = []
        value: Decimal | None = None
        for metric_id in ids:
            v = _metric(calc, metric_id)
            if v is None:
                statuses.append(S.MANUAL_REVIEW)
                notes.append(_reason(calc, metric_id))
                continue
            value = v if value is None else value
            statuses.append(S.COMPLIANT if v >= test.min_pct else S.BREACHED)
            display.append(pct(v) + ("" if at_price is None else f" at the {metric_id.split('@')[1].split('#')[0]}"))
            near[definition] = near.get(definition, False) or _borderline(v, test.min_pct)
        status = _across(statuses)
        readings.append(Reading(definition=definition, label=label, actual=", ".join(display) or None, value=value,
                                status=status, note="; ".join(notes) or None, primary=i == 0))
    s = _settle(test.id, "how free float is measured", readings, ctx)
    borderline = near.get(s.chosen.definition, False) if s.sensitive and s.chosen else any(near.values())
    condition = "the final issue price keeps the free float at the minimum" if s.status is S.CONDITIONAL else None
    shown = s.chosen or readings[0]
    return _record(**_base(test, threshold=f"at least {pct(test.min_pct)}", actual=shown.actual,
                           status=s.status, readings=s.readings, sensitive=s.sensitive, borderline=borderline,
                           condition=condition, evidence=tuple(dict.fromkeys(evidence)), note=s.note))


def _required(calc: CalcResult, metric_id: str) -> Decimal | None:
    record = calc.metrics.get(metric_id)
    return record.value if record is not None and record.usable and record.value else None


_MET_ONLY_IF = re.compile(r"^met only if QIB subscription is above [\d.]+x \(at least [\d.]+x\)(?:; )?")
_ASSUMES = f"subscription conditions assume {ASSUMPTIONS}"


def _threshold_note(note: str | None) -> str:
    """The calculation's note without the restated condition and without the shared method assumptions."""
    text = (note or "").replace("; " + ASSUMPTIONS, "").replace(ASSUMPTIONS, "")
    return _MET_ONLY_IF.sub("", text).strip("; ")


def _threshold_status(calc: CalcResult, metric_id: str, used_up: str) -> tuple[ComplianceStatus, str | None, str]:
    """(status, condition, note) from a subscription-threshold metric of the calculation engine."""
    record = calc.metrics.get(metric_id)
    if record is None:
        return S.MANUAL_REVIEW, None, f"{metric_id} was not computed"
    if record.status is MetricStatus.NOT_MEANINGFUL:
        return S.BREACHED, None, used_up
    if not record.usable or record.value is None:
        return S.MANUAL_REVIEW, None, record.note or "could not be computed"
    note = _threshold_note(record.note)
    if record.value == 0:
        return S.COMPLIANT, None, note
    shown = record.value.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    if shown == record.value:
        shown += Decimal("0.01")
    exact = plain(record.value.quantize(Decimal("0.0001")))
    return S.CONDITIONAL, f"QIB subscription of at least {shown}× (exactly: above {exact}×)", note


def _scenario_view(calc: CalcResult, r: ReviewerInputs, metric: str, fmt: Callable[[Decimal], str]) -> str | None:
    shown = []
    for s in r.scenarios:
        tag = f"{plain(s)}x"
        v = _metric(calc, f"{metric}@{tag}#standard")
        if v is not None:
            shown.append(f"{tag} {fmt(v)}")
    return "expected at a QIB subscription of " + ", ".join(shown) if shown else None


def _holding(test: HoldingTest, calc: CalcResult, r: ReviewerInputs) -> ComplianceTestRecord:
    status, condition, note = _threshold_status(
        calc, "allotment.threshold.holding",
        "the bank's existing holding in the company already reaches the limit before any allotment")
    whole = _metric(calc, "allotment.application_pct_post#standard")
    actual = None if whole is None else f"{pct(whole)} of post-issue shares if the whole application were allotted"
    view = _scenario_view(calc, r, "allotment.pct_post", pct)
    if r.existing_issuer_shares:
        note = f"includes {indian(r.existing_issuer_shares)} shares already held; {note}"
    if status is S.CONDITIONAL:
        note = f"{note}; {_ASSUMES}" if note else _ASSUMES
    return _record(**_base(test, threshold=f"{'below' if test.strict else 'at most'} {pct(test.max_pct)} of post-issue "
                                           "shares", actual=actual, status=status, condition=condition,
                           required_subscription=_required(calc, "allotment.threshold.holding")
                           if status is S.CONDITIONAL else None,
                           evidence=("allotment.threshold.holding", "allotment.application_pct_post#standard",
                                     "allotment.min_feasible_subscription"),
                           note="; ".join(p for p in (note, view) if p)))


_ALLOT_LABELS = {"alone": "This allotment alone (the bank's working)",
                 "with_existing": "This allotment plus IPO holdings in the same industry or group"}


def _sast_labels(test: SastTest) -> dict[str, str]:
    return {"disclosure": f"No disclosure obligation: holding below {pct(test.disclosure_pct)}",
            "open_offer": f"No open-offer obligation: holding below {pct(test.open_offer_pct)}"}


def _allotment_cap(test: AllotmentCapTest, calc: CalcResult, r: ReviewerInputs, bank: BankParams | None,
                   ctx: PolicyContext) -> ComplianceTestRecord:
    cap = test.max_amount * test.unit.multiplier
    labels = _ALLOT_LABELS
    readings: list[Reading] = []
    for i, definition in enumerate(test.definitions):
        metric_id = f"allotment.threshold.allotment_cap#{definition}"
        if definition == "with_existing" and metric_id not in calc.metrics:
            missing = ("the issuer's industry and business group are not entered" if not (r.issuer_industry or
                                                                                          r.issuer_group)
                       else "the bank's holdings are not available")
            readings.append(Reading(definition=definition, label=labels[definition], status=S.MANUAL_REVIEW,
                                    note=missing, primary=i == 0))
            continue
        status, condition, note = _threshold_status(
            calc, metric_id, "existing holdings in the industry or group already use up the cap")
        if definition == "with_existing" and bank is not None:
            untagged = untagged_ipo_holdings(bank)
            if untagged:
                status = max(status, S.MANUAL_REVIEW, key=lambda s: s.rank)
                note = (f"{len(untagged)} IPO holding(s) have no industry or group recorded "
                        f"({', '.join(untagged[:4])}{'…' if len(untagged) > 4 else ''}), so the total in this "
                        f"industry or group cannot be confirmed; {note}")
        readings.append(Reading(definition=definition, label=labels[definition], actual=condition, status=status,
                                note=note or None, primary=i == 0))
    s = _settle(test.id, "whether holdings already in the industry or group count towards the cap", readings, ctx)
    chosen_id = f"allotment.threshold.allotment_cap#{s.chosen.definition}" if s.chosen else None
    view = _scenario_view(calc, r, "allotment.amount", crore)
    assumes = _ASSUMES if any(rd.status is S.CONDITIONAL for rd in readings) else None
    note = "; ".join(n for n in (s.chosen.note if s.chosen else None, s.note, view, assumes) if n)
    application = _metric(calc, "allotment.application_amount#standard")
    condition = required = None
    if s.status is S.CONDITIONAL and chosen_id is not None:
        condition, required = _threshold_status(calc, chosen_id, "")[1], _required(calc, chosen_id)
    return _record(**_base(test, threshold=f"at most {crore(cap)} of allotment in one industry or group",
                           actual=None if application is None else f"application {crore(application)}",
                           status=s.status, readings=s.readings, sensitive=s.sensitive,
                           condition=condition, required_subscription=required,
                           # only figures that exist: a reading with nothing to work from says so in its note
                           evidence=tuple(mid for d in test.definitions
                                          if (mid := f"allotment.threshold.allotment_cap#{d}") in calc.metrics),
                           note=note))


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def _track_record(test: TrackRecordTest, facts: FactSet | None, ctx: PolicyContext) -> ComplianceTestRecord:
    fact = facts.get("rhp.incorporation_date") if facts is not None else None
    threshold = f"at least {test.years} years"
    if fact is None or not fact.usable or not isinstance(fact.value, date):
        return _record(**_base(test, threshold=threshold, status=S.MANUAL_REVIEW, evidence=("rhp.incorporation_date",),
                               note="the date of incorporation was not found in the offer document"))
    incorporated: date = fact.value
    due = _add_years(incorporated, test.years)
    full_years = ctx.as_of.year - incorporated.year - ((ctx.as_of.month, ctx.as_of.day) <
                                                       (incorporated.month, incorporated.day))
    status = S.COMPLIANT if due <= ctx.as_of else S.BREACHED
    borderline = status is S.COMPLIANT and (ctx.as_of - due).days < 183
    original = facts.text("rhp.original_name") if facts is not None else None
    note = (f"measured from incorporation on {incorporated.isoformat()} to the {ctx.as_of_basis} "
            f"({ctx.as_of.isoformat()})" + (f"; incorporated as {original}" if original else "")
            + "; whether the record is 'good' is the reviewer's judgement")
    if status is S.BREACHED:
        note += ("; if the business was carried on earlier by a predecessor entity, the approver may consider that "
                 "history as a deviation")
    return _record(**_base(test, threshold=threshold, actual=f"{full_years} years (incorporated "
                                                             f"{incorporated.isoformat()})",
                           status=status, borderline=borderline, evidence=("rhp.incorporation_date",), note=note))


def _exchange(test: ExchangeTest, facts: FactSet | None, board: Board) -> ComplianceTestRecord:
    listed = facts.text("rhp.listing_exchanges") if facts is not None else None
    threshold = "proposed listing on " + " or ".join(test.exchanges)
    if not listed:
        return _record(**_base(test, threshold=threshold, status=S.MANUAL_REVIEW, evidence=("rhp.listing_exchanges",),
                               note="the proposed listing was not found in the offer document"))
    proposed = [e.strip() for e in listed.split(",") if e.strip()]
    roots = {e.split()[0].upper() for e in test.exchanges}
    matched = [e for e in proposed if e.split()[0].upper() in roots]
    sme_listing = any("SME" in e.upper() or "EMERGE" in e.upper() for e in proposed)
    approval = facts.get("rhp.in_principle_approval_date") if facts is not None else None
    note = ("listing is proposed, subject to final approval after allotment"
            + (f"; in-principle approval dated {approval.value.isoformat()}"
               if approval is not None and approval.usable and isinstance(approval.value, date) else ""))
    if not matched:
        status = S.BREACHED
    elif sme_listing != (board == "sme"):
        status = S.MANUAL_REVIEW
        note = (f"the offer document proposes listing on {listed}, but this note applies the {board} policy; "
                "confirm the board")
    else:
        status = S.COMPLIANT
    return _record(**_base(test, threshold=threshold, actual=listed, status=status,
                           evidence=("rhp.listing_exchanges", "rhp.in_principle_approval_date"), note=note))


def _sast(test: SastTest, calc: CalcResult, r: ReviewerInputs, ctx: PolicyContext) -> ComplianceTestRecord:
    labels = _sast_labels(test)
    meta = {"disclosure": (labels["disclosure"], "allotment.threshold.sast_disclosure"),
            "open_offer": (labels["open_offer"], "allotment.threshold.open_offer")}
    readings: list[Reading] = []
    conditions: dict[str, str | None] = {}
    for i, definition in enumerate(test.definitions):
        label, metric_id = meta[definition]
        status, condition, note = _threshold_status(calc, metric_id, "the bank's existing holding already crosses it")
        conditions[definition] = condition
        readings.append(Reading(definition=definition, label=label, actual=condition, status=status,
                                note=note or None, primary=i == 0))
    s = _settle(test.id, "which takeover-code obligation the policy means (disclosure or open offer)", readings, ctx)
    condition = required = None
    if s.status is S.CONDITIONAL and s.chosen is not None:
        condition = conditions[s.chosen.definition]
        required = _required(calc, meta[s.chosen.definition][1])
    whole = _metric(calc, "allotment.application_pct_post#standard")
    actual = None if whole is None else f"{pct(whole)} of post-issue shares if the whole application were allotted"
    held = (f"includes {indian(r.existing_issuer_shares)} shares already held" if r.existing_issuer_shares else None)
    assumes = _ASSUMES if any(rd.status is S.CONDITIONAL for rd in readings) else None
    return _record(**_base(test, threshold=f"no SEBI takeover-code obligation (disclosure at {pct(test.disclosure_pct)}"
                                           f", open offer at {pct(test.open_offer_pct)})",
                           actual=actual, status=s.status, readings=s.readings, sensitive=s.sensitive,
                           condition=condition, required_subscription=required,
                           evidence=tuple(meta[d][1] for d in test.definitions)
                           + ("allotment.application_pct_post#standard",),
                           note="; ".join(n for n in (held, s.chosen.note if s.chosen else None, s.note, assumes)
                                          if n)))


def _stop_loss(test: StopLossTest, calc: CalcResult) -> ComplianceTestRecord:
    trigger = _metric(calc, "market.stop_loss_trigger")
    amount = _metric(calc, "market.stop_loss_amount")
    actual = None if trigger is None else (f"trigger {rupees(trigger)} per share"
                                           + (f" ({rupees(amount)} below the bid price)" if amount is not None else ""))
    return _record(**_base(test, threshold=f"{pct(test.pct)} below the acquisition price", actual=actual,
                           status=S.MONITORING, evidence=("market.stop_loss_trigger", "market.stop_loss_amount"),
                           note="after listing, the position is squared off or a superior authority's approval is "
                                "sought to continue once the price falls to the trigger"))


_BASE_WORDS = {"net_worth": "net worth", "paid_up_capital_and_reserves": "paid-up capital and reserves",
               "capital_funds": "capital funds",
               "investee_or_bank_capital": "the lower of the company's paid-up capital and the bank's paid-up capital "
                                           "and reserves"}


def _limit(test: LimitTest, rule: LimitRule, calc: CalcResult, ctx: PolicyContext) -> ComplianceTestRecord:
    lid = rule.id
    severity = "critical" if rule.category == "regulatory" else "major"
    limit = _metric(calc, f"limits.{lid}.limit")
    after = _metric(calc, f"limits.{lid}.after")
    before = _metric(calc, f"limits.{lid}.before")
    application = _metric(calc, "allotment.application_amount#standard")
    unit_fv = rule.measure == "investee_holding_face_value"
    shown: Callable[[Decimal], str] = crore if not unit_fv else (lambda v: f"{crore(v)} (face value)")
    evidence = tuple(f"limits.{lid}.{m}" for m in ("limit", "before", "after", "headroom_after", "utilisation_after"))
    base = {"test_id": f"{test.id}:{lid}", "title": rule.name, "kind": "limit", "clause": rule.clause,
            "section": rule.section, "page": rule.page, "severity": severity, "evidence": evidence}
    threshold = f"at most {pct(rule.pct)} of {_BASE_WORDS[rule.base]}" + (f" = {shown(limit)}" if limit is not None
                                                                           else "")
    readings: list[Reading] = []
    borderline = False
    note = "exposure is counted on the full application, which cannot be withdrawn once bid"
    if limit is None:
        return _record(**base, threshold=threshold, status=S.MANUAL_REVIEW, note=_reason(calc, f"limits.{lid}.limit"))
    if after is None:
        if rule.measure in ("single_borrower", "group_borrower") and application is not None:
            alone = S.COMPLIANT if application <= limit else S.BREACHED
            readings = [
                Reading(definition="credit_confirmed", label="Existing credit exposure plus this application",
                        status=S.MANUAL_REVIEW, primary=True,
                        note="the bank's existing credit exposure to the issuer and its group is not in the "
                             "authorised inputs; confirm it with the credit team"),
                Reading(definition="application_only", label="This application alone", actual=crore(application),
                        value=application, status=alone),
            ]
            return _record(**base, threshold=threshold, actual=f"application {crore(application)}",
                           status=S.MANUAL_REVIEW, readings=tuple(readings),
                           note=f"{readings[0].note}; this application alone is {crore(application)} "
                                f"({alone.label.lower()} on its own)")
        return _record(**base, threshold=threshold, status=S.MANUAL_REVIEW, note=_reason(calc, f"limits.{lid}.after"))
    status = S.COMPLIANT if after <= limit else S.BREACHED
    utilisation = _metric(calc, f"limits.{lid}.utilisation_after")
    borderline = status is S.COMPLIANT and utilisation is not None and utilisation >= HUNDRED - BORDERLINE_PCT
    actual = (f"{shown(before)} before, {shown(after)} after" if before is not None else f"{shown(after)} after")
    if utilisation is not None:
        actual += f" ({pct(utilisation)} used)"
    condition = None
    if status is S.BREACHED:
        cap_shares = _metric(calc, f"limits.{lid}.max_application_shares")
        if before is not None and before > limit:
            note = f"already above the limit before this application; {note}"
        elif cap_shares is not None:
            condition = f"the application is reduced to at most {indian(cap_shares)} shares"
    check = calc.checks.get("limits.direct_within_all_forms")
    if check is not None and check.passed is False and rule.measure in ("capital_market_all_forms",
                                                                           "direct_capital_market"):
        if rule.measure == "capital_market_all_forms":
            readings = [Reading(definition="as_entered", label="On the authorised inputs as entered", actual=actual,
                                status=status, primary=False)]
            status = S.MANUAL_REVIEW
            note = ("direct capital-market exposure is larger than exposure in all forms in the authorised inputs, "
                    "which cannot both be right on one basis; confirm the all-forms figure before relying on it; "
                    + note)
        else:
            note = ("the authorised inputs show direct exposure above exposure in all forms (see the all-forms "
                    "limit); this test uses the larger direct figure; " + note)
    if ctx.bank_params_age_days is not None and ctx.bank_params_age_days > ctx.bank_params_max_age_days:
        status = S.MANUAL_REVIEW
        note = (f"the exposure inputs are {ctx.bank_params_age_days} days old (more than "
                f"{ctx.bank_params_max_age_days}); refresh them before relying on this result; " + note)
    if not rule.binding and status is S.COMPLIANT:
        status = S.MANUAL_REVIEW
    return _record(**base, threshold=threshold, actual=actual, status=status, readings=tuple(readings),
                   borderline=borderline, condition=condition, note=note)


_EVIDENCE: dict[str, Callable[[FactSet | None, BankParams | None, CalcInputs], list[str]]] = {}


def _evidence(label: str):  # type: ignore[no-untyped-def]
    def register(fn):  # type: ignore[no-untyped-def]
        _EVIDENCE[name_key(label)] = fn
        return fn
    return register


@_evidence("Outstanding Litigation and Material Developments")
def _ev_litigation(facts: FactSet | None, bank: BankParams | None, x: CalcInputs) -> list[str]:
    text = facts.text("rhp.litigation_summary") if facts is not None else None
    return [f"Litigation summary (offer document): {text}"] if text else []


@_evidence("Other Regulatory and Statutory Disclosures")
def _ev_declarations(facts: FactSet | None, bank: BankParams | None, x: CalcInputs) -> list[str]:
    out = []
    names = {"rhp.wilful_defaulter": "none of the company, promoters or directors is a wilful defaulter or "
                                     "fraudulent borrower",
             "rhp.debarred": "they are not debarred from the capital markets",
             "rhp.fugitive_offender": "no promoter or director is a fugitive economic offender"}
    for key, words in names.items():
        value = facts.flag(key) if facts is not None else None
        if value is False:
            out.append(f"The offer document declares that {words}")
        elif value is True:
            out.append(f"ATTENTION: the offer document does not declare that {words}")
    return out


@_evidence("reviewer check of defaulter lists")
def _ev_defaulter_lists(facts: FactSet | None, bank: BankParams | None, x: CalcInputs) -> list[str]:
    return _ev_declarations(facts, bank, x)


@_evidence("bank relationships list")
def _ev_relationships(facts: FactSet | None, bank: BankParams | None, x: CalcInputs) -> list[str]:
    if bank is None:
        return ["The bank's relationship list is not available"]
    if not bank.relationships:
        return []  # nothing to screen against: the reviewer checks conflicts directly
    names = [x.company] if x.company else []
    if facts is not None:
        for key in ("rhp.promoters",):
            text = facts.text(key)
            if text:
                names += [n.strip() for n in text.split(";") if n.strip()]
        names += list(facts.by_row("rhp.directors"))
        names += list(facts.by_row("rhp.selling_shareholders"))
    keys = {_company_key(n) for n in names if n}

    def related(rel: str) -> bool:
        key = _company_key(rel)
        return key in keys or any(len(k) > 6 and len(key) > 6 and (key in k or k in key) for k in keys)

    hits = [rel for rel in bank.relationships if related(rel)]
    if hits:
        return [f"ATTENTION: in the bank's relationship list: {', '.join(hits)}"]
    return [f"No match for the company, its promoters, directors or selling shareholders in the bank's relationship "
            f"list ({len(bank.relationships)} entries)"]


@_evidence("anchor investors")
def _ev_anchor(facts: FactSet | None, bank: BankParams | None, x: CalcInputs) -> list[str]:
    if facts is None:
        return []
    count = facts.get("anchor.mf_count")
    share = facts.get("anchor.mf_pct")
    if count is not None and count.usable and share is not None and share.usable:
        if isinstance(share.value, Decimal):
            return [f"Anchor book: {count.value} mutual-fund schemes took {_q2(share.value)}% of the anchor portion"]
    return []


def _manual(test: ManualTest, facts: FactSet | None, bank: BankParams | None, x: CalcInputs) -> ComplianceTestRecord:
    found: list[str] = []
    to_read: list[str] = []
    for label in test.evidence:
        fn = _EVIDENCE.get(name_key(label))
        items = fn(facts, bank, x) if fn is not None else []
        found += items
        if not items:
            to_read.append(label)
    note = "a reviewer's judgement is required" + (" and a dated attestation" if test.attestation else "")
    if to_read:
        note += "; read: " + "; ".join(to_read)
    flagged = any(e.startswith("ATTENTION") for e in found)
    return _record(**_base(test, threshold="reviewer's judgement", actual=found[0] if found else None,
                           status=S.MANUAL_REVIEW, evidence=tuple(found), note=note,
                           severity="critical" if flagged else test.severity))


_FINANCIAL_WORDS = ("bank", "finance", "financial", "nbfc", "insurance", "housing finance", "microfinance",
                    "asset management", "securities", "capital markets")


def _financial_sector(test: FinancialSectorTest, x: CalcInputs, r: ReviewerInputs) -> ComplianceTestRecord:
    text = " ".join(t for t in (x.company, r.issuer_industry) if t).lower()
    looks_financial = any(w in text for w in _FINANCIAL_WORDS)
    threshold = test.limit or "applies to banks and financial institutions"
    if looks_financial:
        return _record(**_base(test, threshold=threshold, status=S.MANUAL_REVIEW,
                               note="the issuer's name or industry suggests a bank or financial institution; "
                                    "the reviewer applies this rule"))
    return _record(**_base(test, threshold=threshold, status=S.NOT_APPLICABLE,
                           actual=f"{x.company or 'the issuer'} is not a bank or financial institution",
                           note="judged from the company name and the industry entered; the reviewer can correct it"))


# ------------------------------------------------------------------------------------------------ run


@dataclass(frozen=True)
class ReadingChoice:
    """A rule whose wording admits more than one reading; gate G0 asks which one the bank uses."""
    test_id: str
    board: Board
    title: str
    clause: str
    options: tuple[tuple[str, str], ...]  # (reading, label); the profile's first is the proposal

    @property
    def proposed(self) -> str:
        return self.options[0][0]


def _options(test: PolicyTest) -> tuple[tuple[str, str], ...]:
    """(reading, label) for each reading a rule's wording admits, the profile's proposal first."""
    labels: Mapping[str, str]
    definitions: tuple[str, ...]
    if isinstance(test, RatingTest):
        labels, definitions = _RATING_LABELS, test.definitions
    elif isinstance(test, FreeFloatTest):
        labels, definitions = {d: v[0] for d, v in _FLOAT_READINGS.items()}, test.definitions
    elif isinstance(test, AllotmentCapTest):
        labels, definitions = _ALLOT_LABELS, test.definitions
    elif isinstance(test, SastTest):
        labels, definitions = _sast_labels(test), test.definitions
    else:
        return ()
    return tuple((d, labels[d]) for d in definitions)


def readings_to_adopt(policy: PolicyConfig) -> list[ReadingChoice]:
    """Every rule, on every board, that gate G0 should settle by adopting the bank's reading."""
    out = []
    for board, tests in policy.boards.items():
        for test in tests:
            options = _options(test)
            if len(options) > 1:
                out.append(ReadingChoice(test.id, board, test.title, test.clause, options))
    return out


def validate_confirmation(policy: PolicyConfig, confirmation: PolicyConfirmation) -> None:
    """What gate G0 checks before it records a confirmation, so a wrong one is refused when it is given and not
    when the run is next worked out: it is for the file the rules were transcribed from, and every reading it adopts
    is one the rule has."""
    meta = policy.policy
    if meta.source_sha256 and confirmation.source_sha256 != meta.source_sha256:
        raise PolicyError(f"the confirmed policy file (sha256 {confirmation.source_sha256[:12]}...) is not the one the "
                          f"rules were transcribed from (sha256 {meta.source_sha256[:12]}...)")
    if meta.version and confirmation.version.strip() != meta.version:
        raise PolicyError(f"the rules were transcribed from version {meta.version}, not {confirmation.version.strip()}; "
                          "confirm that version, or have the rules transcribed again from the one in force")
    if meta.effective_date and confirmation.effective_date and confirmation.effective_date != meta.effective_date:
        raise PolicyError(f"the rules were transcribed from the policy effective {meta.effective_date.isoformat()}, "
                          f"not {confirmation.effective_date.isoformat()}")
    _check_adopted(policy, confirmation)


def _check_adopted(policy: PolicyConfig, confirmation: PolicyConfirmation | None) -> None:
    """A reading adopted at G0 must name a rule with alternative readings and one of that rule's readings."""
    if confirmation is None:
        return
    choices = {c.test_id: c for c in readings_to_adopt(policy)}
    for test_id, reading in sorted(confirmation.readings.items()):
        choice = choices.get(test_id)
        if choice is None:
            raise PolicyError(f"a reading was adopted at G0 for {test_id}, which is not a rule with alternative "
                              "readings in this policy")
        if reading not in {d for d, _ in choice.options}:
            raise PolicyError(f"{test_id}: '{reading}' is not one of its readings "
                              f"({', '.join(d for d, _ in choice.options)})")


def policy_gate(policy: PolicyConfig, ctx: PolicyContext) -> str | None:
    """Why automated conclusions are blocked at gate G0, or None when they may be given."""
    meta = policy.policy
    confirmation = ctx.confirmation
    if confirmation is not None:
        if meta.source_sha256 and confirmation.source_sha256 != meta.source_sha256:
            return (f"the confirmed policy file (sha256 {confirmation.source_sha256[:12]}…) is not the one the rules "
                    f"were transcribed from (sha256 {meta.source_sha256[:12]}…)")
        effective = confirmation.effective_date or meta.effective_date
    else:
        if meta.version is None:
            return "the policy carries no version or effective date; a reviewer must confirm the version at gate G0"
        effective = meta.effective_date
    if effective is not None and effective > ctx.as_of:
        return f"the policy version takes effect on {effective.isoformat()}, after {ctx.as_of.isoformat()}"
    return None


_IST = timedelta(hours=5, minutes=30)


def _stamp(at: datetime) -> str:
    """When a reviewer decided, as a person reads it: "14 Oct 2026, 11:00 IST" (another zone keeps its offset)."""
    offset = at.utcoffset()
    if offset is None:
        zone = ""
    elif offset == _IST:
        zone = " IST"
    else:
        minutes = int(offset.total_seconds() // 60)
        hours, rest = divmod(abs(minutes), 60)
        zone = f" UTC{'+' if minutes >= 0 else '-'}{hours:02d}:{rest:02d}"
    return f"{at.day} {at:%b %Y}, {at:%H:%M}{zone}"


def _decide(record: ComplianceTestRecord, decision: ReviewerDecision) -> ComplianceTestRecord:
    if record.computed is not S.MANUAL_REVIEW:
        raise PolicyError(f"{record.test_id} was concluded by the engine ({record.computed.label}); a reviewer decides "
                          "only rules left to manual review, and a breach goes to the approver as a deviation")
    if decision.status is S.NOT_APPLICABLE and record.kind not in ("financial_sector_only", "manual_review"):
        raise PolicyError(f"{record.test_id} cannot be marked not applicable")
    return record.model_copy(update={"status": decision.status, "decision": decision,
                                     "reviewer_note": f"{decision.decided_by}, {_stamp(decision.decided_at)}: "
                                                      f"{decision.rationale}"})


def evaluate_policy(policy: PolicyConfig, board: Board, calc: CalcResult, x: CalcInputs, r: ReviewerInputs,
                    facts: FactSet | None, bank: BankParams | None, ctx: PolicyContext) -> ComplianceResult:
    limits = {rule.id: rule for rule in policy.limits}
    if not policy.tests_for(board):
        raise PolicyError(f"the policy has no rules for the {board} board; nothing can be concluded")
    _check_adopted(policy, ctx.confirmation)
    records: list[ComplianceTestRecord] = []
    for test in policy.tests_for(board):
        if isinstance(test, RatingTest):
            records.append(_rating(test, facts, ctx, x.company))
        elif isinstance(test, MetricMinTest):
            records.append(_metric_min(test, calc, x))
        elif isinstance(test, ProfitYearsTest):
            records.append(_profit_years(test, x, r))
        elif isinstance(test, FreeFloatTest):
            records.append(_free_float(test, calc, ctx))
        elif isinstance(test, HoldingTest):
            records.append(_holding(test, calc, r))
        elif isinstance(test, AllotmentCapTest):
            records.append(_allotment_cap(test, calc, r, bank, ctx))
        elif isinstance(test, TrackRecordTest):
            records.append(_track_record(test, facts, ctx))
        elif isinstance(test, ExchangeTest):
            records.append(_exchange(test, facts, board))
        elif isinstance(test, SastTest):
            records.append(_sast(test, calc, r, ctx))
        elif isinstance(test, StopLossTest):
            records.append(_stop_loss(test, calc))
        elif isinstance(test, LimitTest):
            if bank is None:
                records.append(_record(**_base(test, threshold="each applicable limit", status=S.MANUAL_REVIEW,
                                               note="the bank's authorised exposure inputs are not available")))
            else:
                records += [_limit(test, limits[lid], calc, ctx) for lid in test.limit_ids]
        elif isinstance(test, ManualTest):
            records.append(_manual(test, facts, bank, x))
        elif isinstance(test, FinancialSectorTest):
            records.append(_financial_sector(test, x, r))
        else:  # pragma: no cover - the config union is closed
            raise PolicyError(f"no evaluator for {type(test).__name__}")
    for item in policy.policy.not_specified:
        records.append(ComplianceTestRecord(
            test_id=f"NOT-SPECIFIED:{name_key(item).replace(' ', '-')[:40]}", title=item, kind="not_specified",
            clause="not stated in the policy", threshold="not stated", status=S.NOT_SPECIFIED,
            computed=S.NOT_SPECIFIED, severity="minor", note="the policy does not state this rule; nothing is assumed"))

    known = {rec.test_id for rec in records}
    unknown = sorted((set(ctx.decisions) | set(ctx.notes)) - known)
    if unknown:
        raise PolicyError(f"decisions or notes for unknown tests: {', '.join(unknown)}")
    records = [_decide(rec, ctx.decisions[rec.test_id]) if rec.test_id in ctx.decisions else rec for rec in records]
    records = [rec.model_copy(update={"reviewer_note": "; ".join(n for n in (rec.reviewer_note, ctx.notes[rec.test_id])
                                                                  if n)})
               if rec.test_id in ctx.notes else rec for rec in records]

    blocked = policy_gate(policy, ctx)
    summary = _summary(policy, board, records, blocked, calc)
    if blocked:
        records = [rec if rec.status is S.NOT_SPECIFIED else rec.model_copy(
            update={"status": S.BLOCKED, "blocked_reason": blocked}) for rec in records]
        summary = summary.model_copy(update={"counts": dict(Counter(rec.status.value for rec in records))})
    return ComplianceResult(tests=tuple(records), summary=summary)


def _outcome(records: list[ComplianceTestRecord]) -> str:
    found = {rec.status for rec in records}
    if S.BLOCKED in found:
        return "blocked"
    if S.BREACHED in found:
        return "not_eligible_as_proposed"
    if S.MANUAL_REVIEW in found:
        return "manual_review_required"
    if S.CONDITIONAL in found:
        return "eligible_subject_to_conditions"
    return "eligible"


_OUTCOME_WORDS = {
    "eligible": "Eligible: every tested rule is met",
    "eligible_subject_to_conditions": "Eligible subject to conditions",
    "manual_review_required": "Manual review required before a conclusion",
    "not_eligible_as_proposed": "Not eligible as proposed",
    "blocked": "Blocked at gate G0",
}


def _approval_text(route: ApprovalRoute | None) -> str | None:
    if route is None:
        return None
    text = f"{route.committee} recommends; {route.approver} approves"
    if route.in_absence:
        text += f" ({route.in_absence} in the {route.approver}'s absence)"
    return text + f". Deviations: {route.deviations}" + (f" (policy page {route.page})" if route.page else "")


def _ceiling(calc: CalcResult) -> str | None:
    record = calc.metrics.get("limits.max_application_amount")
    shares = calc.metrics.get("limits.max_application_shares")
    if record is None or not record.usable or record.value is None or shares is None or shares.value is None:
        return None
    binding = (shares.note or "").split(";")[0].replace("binding constraint: ", "")
    return (f"largest application the limits allow: {indian(shares.value)} shares ({crore(record.value)}), "
            f"bound by {binding or 'the limits'}; a ceiling, not a recommendation")


def _strictest(records: list[ComplianceTestRecord]) -> str | None:
    needed = [(rec.required_subscription, rec.test_id) for rec in records
              if rec.status is S.CONDITIONAL and rec.required_subscription is not None]
    if not needed:
        return None
    value, test_id = max(needed)
    shown = value.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    if shown == value:
        shown += Decimal("0.01")
    price_conditions = [rec.test_id for rec in records if rec.status is S.CONDITIONAL and rec.required_subscription
                        is None]
    text = (f"a QIB subscription of at least {shown}× meets every subscription condition (set by {test_id})")
    if price_conditions:
        text += f"; {', '.join(price_conditions)} also depend on the final issue price"
    return text


def _fingerprint(records: list[ComplianceTestRecord], blocked: str | None, calc: CalcResult) -> str:
    """Hash of every conclusion and the calculation fingerprint behind it; a repeat run must reproduce it."""
    payload = json.dumps({"calc": calc.fingerprint, "blocked": blocked,
                          "tests": [[rec.test_id, rec.computed.value, rec.status.value, rec.condition, rec.sensitive,
                                     [[rd.definition, rd.status.value, rd.primary] for rd in rec.readings]]
                                    for rec in records]},
                         sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _summary(policy: PolicyConfig, board: Board, records: list[ComplianceTestRecord],
             blocked: str | None, calc: CalcResult) -> ComplianceSummary:
    """Built from the statuses before gate G0, so a blocked run still shows its full provisional picture."""
    route = policy.approval.get(board)
    counts = Counter(rec.status.value for rec in records)
    provisional = _outcome(records)
    conditions = tuple(f"{rec.test_id}: {rec.condition}" for rec in records if rec.status is S.CONDITIONAL
                       and rec.condition)
    deviations = tuple(rec.test_id for rec in records if rec.status is S.BREACHED)
    manual = tuple(rec.test_id for rec in records if rec.status is S.MANUAL_REVIEW)
    sensitive = tuple(rec.test_id for rec in records if rec.sensitive)
    effective = "blocked" if blocked else provisional
    words = _OUTCOME_WORDS[effective]
    if effective == "blocked":
        headline = f"{words}: {blocked}. Provisional view: {_OUTCOME_WORDS[provisional][0].lower()}" \
                   f"{_OUTCOME_WORDS[provisional][1:]}"
    elif effective == "not_eligible_as_proposed":
        headline = f"{words}: breaches {', '.join(deviations)}"
        if route is not None:
            headline += f". {route.deviations[:1].upper()}{route.deviations[1:]} may approve with deviations"
    elif effective == "manual_review_required":
        headline = f"{words}: {len(manual)} rule(s) need a reviewer's decision"
    elif effective == "eligible_subject_to_conditions":
        headline = f"{words} ({len(conditions)})"
    else:
        headline = words
    return ComplianceSummary(
        board=board, policy_name=policy.policy.name, policy_version=policy.policy.version, outcome=effective,
        provisional_outcome=provisional if blocked else None, headline=headline, counts=dict(counts),
        conditions=conditions, deviations=deviations, manual_reviews=manual, sensitive=sensitive,
        strictest_condition=_strictest(records), ceiling=_ceiling(calc), approval=_approval_text(route),
        blocked_reason=blocked, fingerprint=_fingerprint(records, blocked, calc))
