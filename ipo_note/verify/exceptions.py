"""The exceptions inbox (design v3 section 6; Data Document sections 5, 6 and 7).

Everything a reviewer must look at, in one list, in seven categories:

1. missing field            a mandatory field no source gives, or a placeholder where a value is due
2. conflicting values       sources disagree (the hierarchy proposes, a person decides), or an entry contradicts
                            the offer terms
3. stale data               market snapshots and bank parameters older than the profile allows
4. unsupported calculation  division by zero, a negative denominator, non-comparable periods, assumed inputs
5. policy                   breach, conditional result, manual review, readings and borderline results
6. reconciliation           a check or the reference working differs beyond tolerance
7. document integrity       missing or unrecognised documents, wrong board, scans, PII, extraction doubts

Nothing is chosen silently: a finding carries its sources, and a resolution records the selected value, the
rationale, the source, the reviewer and the time. A resolution answers one finding as it was seen; if the finding
changes afterwards (new document, new entry), the resolution no longer applies and the finding reopens.
Findings are rebuilt from the run on every pass, so an identical run gives an identical list (requirement R23).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from ipo_note.calc.anchor import UNCLASSIFIED_MAJOR_PCT
from ipo_note.calc.engine import CalcResult
from ipo_note.calc.inputs import CalcInputs, ReviewerInputs
from ipo_note.config.models import FieldCatalogue, FieldSpec
from ipo_note.policy.engine import ComplianceResult, crore, indian
from ipo_note.records import (
    SEVERITY_ORDER,
    ComplianceStatus as S,
    DocType,
    DocumentRecord,
    ExceptionCategory as C,
    ExceptionOption,
    ExceptionRecord,
    ExceptionStatus,
    ExceptionSummary,
    MetricStatus,
    Resolution,
    ResolutionKind,
    SnapshotRecord,
)
from ipo_note.verify.facts import RANK, Candidate, Fact, FactSet, FactStatus, concept_of

if TYPE_CHECKING:
    from ipo_note.reconcile.engine import Comparison, ReconciliationReport

SOURCE_NAMES = {
    DocType.RHP: "red herring prospectus", DocType.PROSPECTUS: "prospectus", DocType.DRHP: "draft offer document",
    DocType.NSE_ISSUE_INFO: "exchange issue information", DocType.POST_ANCHOR_PARAMS: "exchange post-anchor parameters",
    DocType.PRICE_BAND_AD: "price band advertisement", DocType.ANCHOR_LETTER: "anchor allocation letter",
    DocType.RATING_RATIONALE: "rating rationale", DocType.MARKET_LINKS: "public market snapshot",
    DocType.REFERENCE_WORKING: "previous working", DocType.REFERENCE_NOTE: "previous note",
}
# Documents a run cannot do without, and how bad their absence is.
REQUIRED_DOCUMENTS: dict[DocType, tuple[str, str]] = {
    DocType.RHP: ("critical", "the offer document"),
    DocType.NSE_ISSUE_INFO: ("major", "the exchange's issue information"),
    DocType.POST_ANCHOR_PARAMS: ("major", "the exchange's post-anchor parameters"),
    DocType.ANCHOR_LETTER: ("major", "the anchor allocation letter"),
    DocType.RATING_RATIONALE: ("major", "the credit rating rationale"),
}
_CATEGORY_ORDER = {c: i for i, c in enumerate(C)}
_SHORT = {C.MISSING_FIELD: "MIS", C.CONFLICT: "CON", C.STALE_DATA: "STL", C.UNSUPPORTED_CALC: "UNS",
          C.POLICY: "POL", C.RECONCILIATION: "REC", C.DOCUMENT_INTEGRITY: "DOC"}


class ExceptionError(ValueError):
    """A resolution that cannot be recorded as given."""


@dataclass(frozen=True)
class ExceptionContext:
    board: str  # the rulebook this run applies
    as_of: datetime  # the run time, the clock staleness is read from
    market_snapshots: Mapping[str, SnapshotRecord] = field(default_factory=dict)  # 'gmp' -> its snapshot
    market_max_age_days: int = 1
    bank_params_age_days: int | None = None
    bank_params_max_age_days: int = 95
    documents: Sequence[DocumentRecord] = ()
    extraction_problems: Mapping[str, Sequence[str]] = field(default_factory=dict)  # doc id -> problems
    low_confidence: float = 0.8
    reconciliation: ReconciliationReport | None = None  # against the bank's own working, note and deck


# ------------------------------------------------------------------------------------------ formatting


def _show(value: object) -> str:
    if isinstance(value, Decimal):
        text = format(value.normalize(), "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "yes" if value else "no"
    return "not stated" if value is None else str(value)


def _fingerprint(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _sentence(text: str | None) -> str:
    """A note written as a fragment ('the bank's exposure is not available...') set after a full stop starts with a
    capital. Notes that begin with a code or an acronym (MB-RATING, IC note) are left alone."""
    if not text:
        return ""
    first = text.split(" ", 1)[0]
    return text if first[:1].isupper() or any(ch.isdigit() for ch in first) else text[:1].upper() + text[1:]


def _make(category: C, code: str, severity: str, title: str, detail: str, subject: str, *,
          evidence: Iterable[str] = (), options: Sequence[ExceptionOption] = (), proposed: str | None = None,
          note: str | None = None) -> ExceptionRecord:
    ident = hashlib.sha256(f"{category.value}|{code}|{subject}".encode()).hexdigest()[:8].upper()
    return ExceptionRecord(
        exception_id=f"EXC-{_SHORT[category]}-{ident}", category=category, code=code, severity=severity,
        title=_sentence(title), detail=_sentence(detail), subject=subject, evidence=tuple(dict.fromkeys(evidence)), options=tuple(options),
        proposed=proposed, note=note,
        fingerprint=_fingerprint(category.value, code, severity, detail, [(o.ref, o.value) for o in options], proposed))


def _fact_field(key: str) -> str:
    return re.split(r"[@#]", key, maxsplit=1)[0]


def _specs_by_fact(catalogue: FieldCatalogue) -> dict[str, FieldSpec]:
    """The spec behind each fact key; of several specs for one fact, the most demanding."""
    found: dict[str, FieldSpec] = {}
    for spec in catalogue.fields:
        key = concept_of(spec.id)
        old = found.get(key)
        if old is None or (spec.critical, spec.mandatory) > (old.critical, old.mandatory):
            found[key] = spec
    return found


def _source_name(c: Candidate) -> str:
    when = f", dated {c.dated.isoformat()}" if c.dated else ""
    return f"{SOURCE_NAMES.get(c.doc_type, c.doc_type.value)} (rank {c.rank}{when})"


def _spec_of(specs: Mapping[str, FieldSpec], key: str) -> FieldSpec | None:
    fid = _fact_field(key)
    return specs.get(fid) or specs.get(concept_of(fid))


# ------------------------------------------------------------------------------------ 1 and 2: the facts


def _field_exceptions(facts: FactSet, specs: Mapping[str, FieldSpec], present: set[DocType]) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    grouped: dict[str, list[Fact]] = {}
    for key, fact in facts.facts.items():
        grouped.setdefault(_fact_field(key), []).append(fact)
    for fid, spec in sorted(specs.items()):
        if not spec.mandatory:
            continue
        related = list(grouped.get(fid, []))
        if spec.type == "table":  # a table's columns are fields of their own ('rhp.peers.pe', 'rhp.litigation.tax')
            related += [f for other, fs in grouped.items() if other.startswith(fid + ".") for f in fs]
        gaps = [f for f in related if f.status in (FactStatus.MISSING, FactStatus.PLACEHOLDER)]
        if related and not gaps:
            continue
        if not related:
            wanted = {DocType(d) for d in spec.source_docs if d in DocType._value2member_map_}
            if wanted and not wanted & present:
                continue  # none of its documents was supplied: reported once, as a missing document
            reason = "no supplied document states it"
            where = ", ".join(sorted(d.value for d in wanted & present)) or "the supplied documents"
            detail = f"{spec.name}: {reason}. Looked in {where}."
            placeholder = False
        else:
            placeholder = all(f.status is FactStatus.PLACEHOLDER for f in gaps)
            lines = [f"{f.key.removeprefix(fid).lstrip('@#') or 'value'}: {f.note or 'no source states it'}"
                     for f in gaps]
            detail = f"{spec.name}: " + "; ".join(lines[:8]) + ("; ..." if len(lines) > 8 else "")
        severity = "critical" if spec.critical else "major"
        title = f"{spec.name} is a placeholder in the offer document" if placeholder else f"{spec.name} is missing"
        out.append(_make(C.MISSING_FIELD, "placeholder" if placeholder else "missing_field", severity, title,
                         detail + " Enter the value with its source, or confirm that it does not apply.", fid,
                         evidence=[fid]))
    return out


def _conflict_exceptions(facts: FactSet, specs: Mapping[str, FieldSpec]) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    for key, fact in sorted(facts.facts.items()):
        if fact.status not in (FactStatus.CONFLICT, FactStatus.RESOLVED, FactStatus.SUPERSEDED):
            continue
        usable = sorted((c for c in fact.candidates if c.usable), key=lambda c: (c.rank, c.doc_id))
        proposed = fact.chosen if fact.status is not FactStatus.RESOLVED else _hierarchy_choice(usable)
        options = [ExceptionOption(ref=c.ref, value=_show(c.record.value) + (f" {c.record.unit}" if c.record.unit
                                                                         and c.record.unit != "text" else ""),
                                   source=_source_name(c), rank=c.rank, proposed=c is proposed) for c in usable]
        spec = _spec_of(specs, key)
        name = spec.name if spec else key
        says = "; ".join(f"{o.source} says {o.value}" for o in options)
        if fact.status is FactStatus.SUPERSEDED:
            out.append(_make(C.CONFLICT, "superseded", "info", f"{name}: a later filing replaces an earlier value",
                             f"{says}. {fact.note}.", key, evidence=[c.ref for c in usable],
                             options=options, proposed=proposed.ref if proposed else None))
            continue
        severity = "critical" if spec and spec.critical else "major"
        why = f"The source hierarchy proposes {proposed.ref}." if proposed else ""
        out.append(_make(C.CONFLICT, "sources_disagree", severity, f"{name}: sources disagree",
                         f"{says}. {why} A reviewer selects the value and records why.", key,
                         evidence=[c.ref for c in usable], options=options,
                         proposed=proposed.ref if proposed else None))
    return out


def _hierarchy_choice(usable: Sequence[Candidate]) -> Candidate | None:
    return usable[0] if usable else None


# --------------------------------------------------------------------------------- 3: stale data


def _stale_exceptions(ctx: ExceptionContext, r: ReviewerInputs) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    for name, snap in sorted(ctx.market_snapshots.items()):
        age = snap.staleness_days(ctx.as_of)
        if age > ctx.market_max_age_days:
            out.append(_make(C.STALE_DATA, "market_snapshot", "major" if age > 7 else "minor",
                             f"The {name} snapshot is {age:.1f} days old",
                             f"Retrieved {snap.retrieved_at.isoformat(timespec='minutes')} from {snap.source_url}; "
                             f"the profile allows {ctx.market_max_age_days} day(s). Market indicators are not relied "
                             "on for compliance; refresh before the note is read.", f"snapshot.{name}",
                             evidence=[f"snapshot.{name}"]))
    if r.gmp is not None and "gmp" not in ctx.market_snapshots:
        out.append(_make(C.STALE_DATA, "undated_entry", "minor", "The grey-market premium has no source and time",
                         "A changeable market value needs the time it was read and where from, so the reader can "
                         "judge how old it is. Record the source with the entry.", "reviewer.gmp",
                         evidence=["reviewer.gmp"]))
    age_days = ctx.bank_params_age_days
    if age_days is None:
        out.append(_make(C.STALE_DATA, "bank_parameters", "major", "The bank's exposure inputs carry no date",
                         "Limits are tested against the bank's exposure figures; without their date they cannot be "
                         "called current.", "bank.exposure", evidence=["bank.exposure"]))
    elif age_days > ctx.bank_params_max_age_days:
        out.append(_make(C.STALE_DATA, "bank_parameters", "major",
                         f"The bank's exposure inputs are {age_days} days old",
                         f"The profile allows {ctx.bank_params_max_age_days} days. The limits that depend on them go "
                         "to manual review until the figures are refreshed.", "bank.exposure",
                         evidence=["bank.exposure"]))
    return out


# ------------------------------------------------------------- 4: unsupported calculations, missing inputs


def _roots(calc: CalcResult, metric_id: str, seen: set[str]) -> list[tuple[str, str]]:
    """(ref, name) of the inputs that are missing at the bottom of an uncomputed metric."""
    record = calc.metrics.get(metric_id)
    if record is None or metric_id in seen:
        return []
    seen.add(metric_id)
    found: list[tuple[str, str]] = []
    for inp in record.inputs:
        if inp.ref.startswith("metric:"):
            found += _roots(calc, inp.ref.removeprefix("metric:"), seen)
        elif inp.value is None:
            found.append((inp.ref, inp.name))
    return found


def _base_id(metric_id: str) -> str:
    return re.split(r"[@#]", metric_id, maxsplit=1)[0]


_REVIEWER_NEED = {"application_amount": "major", "application_shares": "major"}
_POLICY_COVERED = ("allotment.threshold", "limits.")  # a used-up limit is a policy finding, not a calculation one


def _calc_exceptions(calc: CalcResult, specs: Mapping[str, FieldSpec]) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    invalid: dict[str, list[str]] = {}
    not_meaningful: dict[str, list[str]] = {}
    needs: dict[tuple[str, str], set[str]] = {}
    refs_of: dict[tuple[str, str], set[str]] = {}
    for metric_id, m in sorted(calc.metrics.items()):
        if m.status is MetricStatus.INVALID:
            invalid.setdefault(_base_id(metric_id), []).append(m.note or metric_id)
        elif m.status is MetricStatus.NOT_MEANINGFUL and not metric_id.startswith(_POLICY_COVERED):
            not_meaningful.setdefault(_base_id(metric_id), []).append(m.note or metric_id)
        elif m.status is MetricStatus.NOT_COMPUTED:
            for ref, name in _roots(calc, metric_id, set()):
                # one bank parameter feeds several limits: one finding, named by what is missing
                group = "bank." + re.sub(r"\W+", "_", name) if ref.startswith(("bank.", "policy.")) else ref
                needs.setdefault((group, name), set()).add(_base_id(metric_id))
                refs_of.setdefault((group, name), set()).add(ref)
    for base, notes in sorted(invalid.items()):
        out.append(_make(C.UNSUPPORTED_CALC, "invalid", "major", f"{calc.metrics[_first(calc, base)].name} cannot be "
                         "calculated", "; ".join(dict.fromkeys(notes)) + ". The figure is shown as not available, "
                         "never as zero.", base, evidence=[base]))
    for base, notes in sorted(not_meaningful.items()):
        out.append(_make(C.UNSUPPORTED_CALC, "not_meaningful", "info", f"{calc.metrics[_first(calc, base)].name} is "
                         "not meaningful", "; ".join(dict.fromkeys(notes)) + ". Shown as NM.", base, evidence=[base]))
    for (ref, name), metrics in sorted(needs.items()):
        sources = sorted(refs_of[(ref, name)])
        # by name: a reviewer reads "Group borrower exposure: headroom after", not an engine id
        names = list(dict.fromkeys(calc.metrics[_first(calc, m)].name for m in sorted(metrics)))
        dependents = "; ".join(names[:5]) + ("; and others" if len(names) > 5 else "")
        if ref.startswith("reviewer."):
            field_name = ref.removeprefix("reviewer.")
            out.append(_make(C.MISSING_FIELD, "reviewer_entry", _REVIEWER_NEED.get(field_name, "minor"),
                             f"{name} not entered",
                             f"Only a person can enter it; {len(metrics)} figure(s) wait for it: {dependents}.",
                             ref, evidence=[ref]))
        elif ref.startswith(("bank.", "policy.")):
            out.append(_make(C.MISSING_FIELD, "bank_parameter", "major", f"{name} not available",
                             f"Not among the bank's authorised inputs; {len(metrics)} figure(s) wait for it: "
                             f"{dependents}.", ref, evidence=sources))
        else:
            key = ref.split(":", 1)[-1]
            spec = _spec_of(specs, key)
            if spec is not None and spec.mandatory:
                continue  # already raised as a missing mandatory field
            out.append(_make(C.MISSING_FIELD, "needed_field", "minor", f"{name} not found",
                             f"No source states it; {len(metrics)} figure(s) wait for it: {dependents}.",
                             _fact_field(key), evidence=[key]))
    conventions: dict[str, tuple[str, int]] = {}
    for m in calc.metrics.values():
        for inp in m.inputs:
            if inp.assumed:
                name, n = conventions.get(inp.ref, (inp.name, 0))
                conventions[inp.ref] = (name, n + 1)
    if conventions:
        lines = [f"{name} ({ref}, used in {n} figure(s))" for ref, (name, n) in sorted(conventions.items())]
        out.append(_make(C.UNSUPPORTED_CALC, "assumed_inputs", "info", "Figures that rest on an assumed input",
                         "These inputs come from the reference working's conventions, not from a source document: "
                         + "; ".join(lines) + ". They are used only on the template-parity basis.", "calc.assumed",
                         evidence=sorted(conventions)))
    return out


def _first(calc: CalcResult, base: str) -> str:
    return next(mid for mid in sorted(calc.metrics) if _base_id(mid) == base)


# ---------------------------------------------------------------------------------- 6: reconciliation


def _check_exceptions(calc: CalcResult) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    for check in sorted(calc.failed_checks, key=lambda c: c.check_id):
        def amount(value: Decimal | None, unit: str | None = check.unit) -> str:
            return crore(value) if unit == "rupee" and value is not None else _show(value)

        out.append(_make(C.RECONCILIATION, "check_failed", check.severity, f"Check failed: {check.description}",
                         f"expected {amount(check.expected)}, found {amount(check.actual)}, difference "
                         f"{amount(check.difference)} (tolerance {amount(check.tolerance)})"
                         + (f"; {check.note}" if check.note else ""), check.check_id,
                         evidence=list(check.refs) or [check.check_id]))
    unrun = [c for c in calc.unresolved_checks]
    if unrun:
        out.append(_make(C.RECONCILIATION, "check_not_run", "info", f"{len(unrun)} check(s) could not run",
                         "An input is missing, so these identities were not tested: "
                         + "; ".join(c.description for c in sorted(unrun, key=lambda c: c.check_id)[:8])
                         + ("; ..." if len(unrun) > 8 else ""), "calc.checks",
                         evidence=[c.check_id for c in unrun]))
    return out


# ------------------------------------------------------------------------------------------ the anchor book


def _anchor_exceptions(calc: CalcResult, present: set[DocType]) -> list[ExceptionRecord]:
    """What a person has to settle about the anchor book. A figure that disagrees with the letter's own totals is
    already a failed check (see _check_exceptions); these two are the gaps a check cannot show."""
    book = calc.anchor
    if book is None:
        if DocType.ANCHOR_LETTER not in present:
            return []  # the missing letter is a finding of its own
        return [_make(C.MISSING_FIELD, "anchor_lines", "major", "The allocation letter's investors were not read",
                      "The letter is in the pack, but no table of allocations could be read from it, so the anchor "
                      "book (who the anchors are, how concentrated it is, how much is domestic) cannot be analysed.",
                      "anchor.allocation_rows", evidence=["anchor.allocation_rows"])]
    unknown = book.with_origin("unclassified")
    if not unknown:
        return []
    shares = sum((i.shares for i in unknown), Decimal(0))
    share = shares / book.total_shares * 100 if book.total_shares else Decimal(0)
    names = "; ".join(f"{i.label} ({indian(i.shares)} shares)" for i in unknown[:8]) + ("; ..." if len(unknown) > 8 else "")
    severity = "major" if share >= UNCLASSIFIED_MAJOR_PCT else "minor"
    return [_make(C.MISSING_FIELD, "anchor_origin", severity,
                  f"{len(unknown)} anchor investor(s) not classified as domestic or foreign",
                  f"Nothing in the name decides it: {names}. Together they hold {share:.2f}% of the anchor book, shown "
                  "apart from the domestic and foreign shares until a reviewer decides each investor.",
                  "reviewer.anchor_origin", evidence=[f"anchor.investor.shares@{i.rank}" for i in unknown])]


_REFERENCE_SOURCE = {"working": "Bank's working", "note": "Bank's note", "deck": "Exposure deck",
                     "documents": "Source documents"}
_REFERENCE_ACTION = {
    "link_error": "Correct the link in the bank's working, or record why it stands.",
    "unsupported_input": "Trace the figure to a source document, or replace it with the sourced figure.",
    "follows_from_other_differences": "Clears when the cells it is computed from are corrected.",
    "transcription_error": "Correct the figure in the bank's document, or record why it stands.",
    "copied_column": "Re-enter the column from the RHP.",
    "designation_error": "Use the designations the RHP gives.",
    "policy_misquote": "Quote the policy as it is written.",
    "broken_template": "Repair the template before it is used again.",
    "label_formula_mismatch": "Make the label and the formula agree.",
    "typed_in_constant": "Link the figure to its input cell, so it follows when the input changes.",
    "basis_difference": "Choose the basis to state, and say which it is; both figures are shown.",
    "lot_rounding": "Round the application to whole lots.",
    "unfilled_input": "Fill in the input, or record why it is left blank.",
    "internally_inconsistent": "Correct the figure that is wrong, so the document agrees with itself.",
    "as_of_mismatch": "State the date each figure is taken at.",
    "template_changed": "The template has changed: update the reference map before relying on this comparison.",
    "omitted": "Add what is missing, from the RHP.",
}


def _first_lower(text: str) -> str:
    first = text.split(" ", 1)[0]
    return text if len(first) > 1 and (first.isupper() or any(ch.isupper() for ch in first[1:])) else \
        text[:1].lower() + text[1:]


def _common_label(labels: Sequence[str]) -> str:
    """What a group's labels share, cut at a word boundary: 'Peer comparison: RoNW(%)' for the rows of one column."""
    prefix = labels[0]
    for label in labels[1:]:
        while not label.startswith(prefix):
            prefix = prefix[:-1]
    if prefix in labels:
        return prefix.rstrip(" ,:")
    cut = max(prefix.rfind(", "), prefix.rfind(": "))
    return prefix[:cut].rstrip(" ,:") if cut >= 4 else ""


def _reference_exceptions(report: ReconciliationReport | None) -> list[ExceptionRecord]:
    """Differences against the bank's own working, note and deck: one finding per document, kind and severity, so
    five rows of a copied column are one decision for the reviewer, not five. Never critical: these say where the
    bank's reference and the product part and why; the product's own figures are checked by the other findings."""
    if report is None:
        return []
    groups: dict[tuple[str, str, str], list[Comparison]] = {}
    for c in report.comparisons:
        if c.kind.value != "agrees":
            groups.setdefault((c.source, c.kind.value, c.severity or "info"), []).append(c)
    out: list[ExceptionRecord] = []
    for (source, kind, severity), items in groups.items():
        where, what = _REFERENCE_SOURCE.get(source, source), _first_lower(items[0].kind.label)
        if len(items) == 1:
            title, detail = f"{where}: {what} ({_first_lower(items[0].label)})", items[0].explanation
        else:
            shown = items[:12]
            common = _common_label([c.label for c in items])
            title = f"{where}: {what} ({_first_lower(common) + ', ' if common else ''}{len(items)} items)"
            detail = "\n".join(f"{i}. {c.label} ({c.locator}): {c.explanation}" for i, c in enumerate(shown, 1))
            if len(items) > len(shown):
                detail += f"\n{len(items) - len(shown)} more are listed on the working's Reconciliation sheet."
        evidence: list[str] = []
        for c in items:
            evidence.append(f"{c.doc_id} {c.locator}" if c.doc_id else c.locator)
            evidence.extend(c.evidence)
        out.append(_make(C.RECONCILIATION, kind, severity, title, detail, f"reference.{source}.{kind}.{severity}",
                         evidence=evidence, note=_REFERENCE_ACTION.get(kind)))
    return out


# ------------------------------------------------------------------------------------------- 5: policy


def _policy_exceptions(compliance: ComplianceResult) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    summary = compliance.summary
    if summary.blocked_reason:
        out.append(_make(C.POLICY, "policy_gate", "critical", "Gate G0: policy version not confirmed",
                         f"{summary.blocked_reason}. Until a reviewer confirms the version, no compliance conclusion "
                         f"is given; the provisional picture is: {summary.provisional_outcome or 'not available'}.",
                         "policy.gate", evidence=["policy"]))
        return out
    unlisted = [t for t in compliance.tests if t.status is S.NOT_SPECIFIED]
    for t in compliance.tests:
        ev = [t.test_id, *t.evidence]
        where = " · ".join(p for p in (t.section, f"page {t.page}" if t.page else None) if p)
        cite = f" ({t.clause}{'; ' + where if where else ''})"
        severity = t.severity if t.severity in ("critical", "major", "minor") else "major"
        if t.status is S.BREACHED:
            reviewer = (f" The reviewer concluded this on {t.decision.decided_at.isoformat(timespec='minutes')}: "
                        f"{t.decision.rationale}" if t.decision else "")
            out.append(_make(C.POLICY, "breach", "critical", f"{t.title}: breached",
                             f"Required: {t.threshold}. Found: {t.actual or 'see the readings'}.{reviewer} A breach "
                             f"goes to the approver as a deviation{cite}.", t.test_id, evidence=ev))
        elif t.status is S.CONDITIONAL:
            out.append(_make(C.POLICY, "condition", "major", f"{t.title}: holds only on a condition",
                             f"Required: {t.threshold}. The result holds if {t.condition or 'the stated condition is met'}"
                             f"{cite}.", t.test_id, evidence=ev))
        elif t.status is S.MANUAL_REVIEW:
            out.append(_make(C.POLICY, "manual_review", severity, f"{t.title}: needs a reviewer's judgement",
                             f"Required: {t.threshold}. {_sentence(t.note)}{cite}".strip(), t.test_id, evidence=ev))
        elif t.decision is not None:  # decided: compliant or not applicable
            d = t.decision
            record = _make(C.POLICY, "manual_review", severity, f"{t.title}: needs a reviewer's judgement",
                           f"Required: {t.threshold}. {_sentence(t.note)}{cite}".strip(), t.test_id, evidence=ev)
            out.append(_decided(record, d.rationale, d.status.label,
                                ", ".join(d.evidence) or f"reviewer decision, {d.decided_by}", d.decided_by,
                                d.decided_at))
        if t.sensitive and t.status not in (S.MANUAL_REVIEW, S.BLOCKED):
            out.append(_make(C.POLICY, "reading_adopted", "info", f"{t.title}: result depends on the reading",
                             t.note or "another reading of the wording gives a different result", t.test_id, evidence=ev))
        if t.borderline and t.status not in (S.BLOCKED, S.NOT_APPLICABLE):
            out.append(_make(C.POLICY, "borderline", "info", f"{t.title}: close to the threshold",
                             f"Required: {t.threshold}. Found: {t.actual or 'see the readings'}; within the "
                             "borderline margin, so a small change in the final price or application can flip it.",
                             t.test_id, evidence=ev))
    if unlisted:
        out.append(_make(C.POLICY, "not_specified", "info", f"{len(unlisted)} rule(s) are not in the policy extract",
                         "The previous IC note applies them, but the policy extract does not state them, so they are "
                         "listed and not invented: " + "; ".join(t.title for t in unlisted) + ".", "policy.unlisted",
                         evidence=[t.test_id for t in unlisted]))
    return out


def _decided(record: ExceptionRecord, rationale: str, selected: str, source: str, by: str,
             at: datetime) -> ExceptionRecord:
    resolution = Resolution(exception_id=record.exception_id, fingerprint=record.fingerprint,
                            kind=ResolutionKind.SELECTED, selected_value=selected, rationale=rationale, source=source,
                            resolved_by=by, resolved_at=at)
    return record.model_copy(update={"status": ExceptionStatus.RESOLVED, "resolution": resolution})


# ------------------------------------------------------- 2 and 7: entries against the offer, the documents


def _entry_exceptions(x: CalcInputs, r: ReviewerInputs, ctx: ExceptionContext) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    lot, cap, floor = x.lot_size.value, x.price_cap.value, x.price_floor.value
    bid = r.bid_price if r.bid_price is not None else cap
    if r.bid_price is not None and floor is not None and cap is not None and not floor <= r.bid_price <= cap:
        out.append(_make(C.CONFLICT, "bid_outside_band", "critical", "The bid price is outside the price band",
                         f"Entered ₹{_show(r.bid_price)}; the band is ₹{_show(floor)} to ₹{_show(cap)}. A bid outside "
                         "the band is rejected by the exchange.", "reviewer.bid_price", evidence=["reviewer.bid_price"]))
    amount = r.application_amount
    shares = r.application_shares
    if lot and bid and amount is not None and amount < lot * bid:
        out.append(_make(C.CONFLICT, "below_one_lot", "major", "The application is below one lot",
                         f"₹{_show(amount)} buys less than one lot of {indian(lot)} shares at ₹{_show(bid)} "
                         f"(₹{_show(lot * bid)}); nothing can be bid.", "reviewer.application_amount",
                         evidence=["reviewer.application_amount"]))
    if lot and bid and amount is not None and shares is not None and abs(amount - shares * bid) >= lot * bid:
        out.append(_make(C.CONFLICT, "amount_and_shares_differ", "major", "The application amount and shares differ",
                         f"₹{_show(amount)} and {indian(shares)} shares at ₹{_show(bid)} are different applications; "
                         "enter one.", "reviewer.application", evidence=["reviewer.application_amount",
                                                                        "reviewer.application_shares"]))
    qty = x.max_bid_qty_qib.value
    if lot and bid and qty:
        wanted = shares if shares is not None else (amount // (lot * bid)) * lot if amount is not None else None
        if wanted is not None and wanted > qty:
            out.append(_make(C.CONFLICT, "above_max_bid", "critical", "The application exceeds the maximum QIB bid",
                             f"{indian(wanted)} shares against a maximum bid of {indian(qty)} shares"
                             + (f" ({crore(qty * bid)})" if bid else "") + "; the exchange accepts no larger bid.",
                             "reviewer.application", evidence=["reviewer.application_amount", "issue.max_bid_qty_qib"]))
    if x.board in ("mainboard", "sme") and x.board != ctx.board:
        out.append(_make(C.DOCUMENT_INTEGRITY, "wrong_board", "critical", "The documents and the rulebook disagree on "
                         "the board", f"The documents describe a {x.board} issue; this run applies the {ctx.board} "
                         "policy and limits. Every compliance conclusion would use the wrong rules.", "run.board",
                         evidence=["issue.board"]))
    return out


def _document_exceptions(facts: FactSet, ctx: ExceptionContext) -> list[ExceptionRecord]:
    out: list[ExceptionRecord] = []
    present = {c.doc_type for f in facts.facts.values() for c in f.candidates} | {d.doc_type for d in ctx.documents}
    for doc_type, (severity, label) in REQUIRED_DOCUMENTS.items():
        if doc_type in present:
            continue
        extra = ""
        if doc_type is DocType.RHP and DocType.DRHP in present:
            extra = " Only the draft offer document was found; the red herring prospectus supersedes it."
        out.append(_make(C.DOCUMENT_INTEGRITY, "missing_document", severity, f"{label.capitalize()} was not supplied",
                         f"No {doc_type.value} document is in the pack, so the fields that come from it are missing."
                         + extra, f"document.{doc_type.value}", evidence=[f"document.{doc_type.value}"]))
    unconfirmed = [d for d in ctx.documents if d.needs_confirmation and d.confirmed_by is None]
    if unconfirmed:
        out.append(_make(C.DOCUMENT_INTEGRITY, "classes_unconfirmed", "major",
                         f"{len(unconfirmed)} document(s) await classification at gate G0",
                         "How a document may be used (public, internal, restricted) must be confirmed before it is "
                         "processed: " + "; ".join(d.file_name for d in unconfirmed[:8])
                         + ("; ..." if len(unconfirmed) > 8 else ""), "documents.classes",
                         evidence=[d.doc_id for d in unconfirmed]))
    for d in sorted(ctx.documents, key=lambda d: d.doc_id):
        if d.doc_type is DocType.UNKNOWN:
            out.append(_make(C.DOCUMENT_INTEGRITY, "unknown_type", "major", f"{d.file_name}: type not recognised",
                             "The document matches no known type, so nothing is read from it until a reviewer says "
                             "what it is.", d.doc_id, evidence=[d.doc_id]))
        if d.pii_hits:
            kinds = ", ".join(f"{k} ×{n}" for k, n in sorted(d.pii_hits.items()))
            out.append(_make(C.DOCUMENT_INTEGRITY, "pii_found", "info", f"{d.file_name}: personal data found",
                             f"Patterns of personal data were found ({kinds}). They are masked in every output.",
                             d.doc_id, evidence=[d.doc_id]))
        if d.scanned_pages:
            out.append(_make(C.DOCUMENT_INTEGRITY, "scanned_pages", "minor",
                             f"{d.file_name}: {d.scanned_pages} scanned page(s)",
                             "Scanned pages carry no text layer; their figures are read from the page image and "
                             "shown beside it for checking.", d.doc_id, evidence=[d.doc_id]))
        if d.hidden_sheets_skipped:
            out.append(_make(C.DOCUMENT_INTEGRITY, "hidden_sheets", "info", f"{d.file_name}: hidden sheets not read",
                             f"{d.hidden_sheets_skipped} hidden sheet(s) were skipped on purpose and never opened.",
                             d.doc_id, evidence=[d.doc_id]))
        if d.supersedes:
            out.append(_make(C.DOCUMENT_INTEGRITY, "supersedes", "info", f"{d.file_name}: replaces an earlier version",
                             f"It supersedes {d.supersedes}; facts from the older version are used only where this "
                             "one is silent.", d.doc_id, evidence=[d.doc_id, d.supersedes]))
    for doc_id, problems in sorted(ctx.extraction_problems.items()):
        if problems:
            out.append(_make(C.DOCUMENT_INTEGRITY, "extractor_problem", "minor",
                             f"{doc_id}: {len(problems)} extraction problem(s)",
                             "; ".join(list(problems)[:8]) + ("; ..." if len(problems) > 8 else ""), doc_id,
                             evidence=[doc_id]))
    shaky: dict[str, list[str]] = {}
    for key, fact in sorted(facts.facts.items()):
        if fact.usable and fact.chosen is not None and fact.chosen.record.evidence_confidence < ctx.low_confidence:
            shaky.setdefault(fact.chosen.doc_id, []).append(f"{key} ({fact.chosen.record.evidence_confidence:.2f})")
    for doc_id, items in sorted(shaky.items()):
        out.append(_make(C.DOCUMENT_INTEGRITY, "low_confidence", "minor",
                         f"{doc_id}: {len(items)} field(s) read with low confidence",
                         "Check these against the page: " + "; ".join(items[:8]) + ("; ..." if len(items) > 8 else ""),
                         f"{doc_id}.confidence", evidence=[i.split(" ")[0] for i in items]))
    return out


# --------------------------------------------------------------------------------------------- the list


def build_exceptions(facts: FactSet, catalogue: FieldCatalogue, calc: CalcResult, x: CalcInputs, r: ReviewerInputs,
                     compliance: ComplianceResult | None, ctx: ExceptionContext) -> list[ExceptionRecord]:
    """Every finding of the run, strongest first. Resolutions are applied separately (apply_resolutions)."""
    specs = _specs_by_fact(catalogue)
    present = {c.doc_type for f in facts.facts.values() for c in f.candidates} | {d.doc_type for d in ctx.documents}
    found = [*_field_exceptions(facts, specs, present), *_conflict_exceptions(facts, specs),
             *_stale_exceptions(ctx, r), *_calc_exceptions(calc, specs), *_check_exceptions(calc),
             *_anchor_exceptions(calc, present),
             *(_policy_exceptions(compliance) if compliance is not None else []),
             *_entry_exceptions(x, r, ctx), *_document_exceptions(facts, ctx),
             *_reference_exceptions(ctx.reconciliation)]
    unique = {e.exception_id: e for e in found}
    if len(unique) != len(found):
        dupes = sorted(k for k, n in Counter(e.exception_id for e in found).items() if n > 1)
        raise ExceptionError(f"two findings share an id: {', '.join(dupes)}")
    return sorted(found, key=lambda e: (SEVERITY_ORDER[e.severity], _CATEGORY_ORDER[e.category], e.subject,
                                        e.exception_id))


# ------------------------------------------------------------------------------------------ resolving


def _validate(exc: ExceptionRecord, res: Resolution) -> None:
    if res.kind is ResolutionKind.ACKNOWLEDGED and exc.severity != "info":
        raise ExceptionError(f"{exc.exception_id}: only information items can be acknowledged; a {exc.severity} "
                             "finding needs a decision and a rationale")
    if exc.options:
        refs = {o.ref for o in exc.options}
        if res.kind is ResolutionKind.SELECTED and res.selected_value not in refs:
            raise ExceptionError(f"{exc.exception_id}: select one of the sources ({', '.join(sorted(refs))})")
        if res.kind is ResolutionKind.ACCEPTED:
            raise ExceptionError(f"{exc.exception_id}: sources disagree, so a source must be selected, not accepted")


def apply_resolutions(exceptions: Sequence[ExceptionRecord], resolutions: Iterable[Resolution]) -> list[ExceptionRecord]:
    """Attach reviewer resolutions. The latest resolution of a finding wins; one made for a different version of the
    finding (its facts changed since) is kept out and the finding reopens, with the reason."""
    by_id = {e.exception_id: e for e in exceptions}
    latest: dict[str, Resolution] = {}
    for res in sorted(resolutions, key=lambda x: x.resolved_at):
        if res.exception_id not in by_id:
            raise ExceptionError(f"{res.exception_id}: no such finding in this run")
        latest[res.exception_id] = res
    out = []
    for exc in exceptions:
        chosen = latest.get(exc.exception_id)
        if chosen is None:
            out.append(exc)
            continue
        res = chosen
        if res.fingerprint != exc.fingerprint:
            out.append(exc.model_copy(update={
                "status": ExceptionStatus.REOPENED, "resolution": None,
                "note": f"{res.resolved_by} resolved an earlier version of this finding on "
                        f"{res.resolved_at.isoformat(timespec='minutes')}; it has changed since, so it needs a new "
                        "decision"}))
        else:
            _validate(exc, res)
            status = ExceptionStatus.ACKNOWLEDGED if res.kind is ResolutionKind.ACKNOWLEDGED else ExceptionStatus.RESOLVED
            out.append(exc.model_copy(update={"status": status, "resolution": res}))
    return out


def acknowledge_info(exceptions: Sequence[ExceptionRecord], *, reason: str, by: str, at: datetime) -> list[Resolution]:
    """One reason for every open information item (design v3 section 6); other severities are never swept up."""
    return [Resolution(exception_id=e.exception_id, fingerprint=e.fingerprint, kind=ResolutionKind.ACKNOWLEDGED,
                       rationale=reason, resolved_by=by, resolved_at=at)
            for e in exceptions if e.severity == "info" and e.status in (ExceptionStatus.OPEN, ExceptionStatus.REOPENED)]


def source_selections(exceptions: Iterable[ExceptionRecord]) -> dict[str, str]:
    """Fact key -> chosen source reference, from resolved conflicts: rebuild the FactSet with these (gate G1)."""
    return {e.subject: e.resolution.selected_value for e in exceptions
            if e.code == "sources_disagree" and e.status is ExceptionStatus.RESOLVED and e.resolution is not None
            and e.resolution.selected_value is not None}


def conflict_selections(facts: FactSet, catalogue: FieldCatalogue, resolutions: Iterable[Resolution]) -> dict[str, str]:
    """The sources a reviewer selected for conflicting facts, ready to rebuild the FactSet with (gate G1).

    Only a resolution that still fits the conflict as it stands counts: if a new document changed the candidates,
    the old choice is not carried over and the conflict stays open."""
    conflicts = [e for e in _conflict_exceptions(facts, _specs_by_fact(catalogue)) if e.code == "sources_disagree"]
    ids = {e.exception_id for e in conflicts}
    return source_selections(apply_resolutions(conflicts, [r for r in resolutions if r.exception_id in ids]))


def summarize(exceptions: Sequence[ExceptionRecord]) -> ExceptionSummary:
    open_items = [e for e in exceptions if e.needs_attention]
    blocking = tuple(e.exception_id for e in exceptions if e.blocks_approval)
    by_category = Counter(e.category.value for e in exceptions)
    by_severity = Counter(e.severity for e in exceptions)
    open_by = Counter(e.severity for e in open_items)
    if blocking:
        headline = (f"{len(blocking)} critical finding(s) block approval; {len(open_items) - len(blocking)} more "
                    "need a reviewer")
    elif open_items:
        headline = f"{len(open_items)} finding(s) need a reviewer before the note goes to the approver"
    else:
        headline = "No open findings"
    return ExceptionSummary(
        total=len(exceptions), open=len(open_items), by_category=dict(sorted(by_category.items())),
        by_severity={k: by_severity.get(k, 0) for k in SEVERITY_ORDER} | {f"open_{k}": open_by.get(k, 0)
                                                                         for k in SEVERITY_ORDER},
        blocking=blocking, can_approve=not blocking, headline=headline,
        fingerprint=_fingerprint([(e.exception_id, e.fingerprint, e.status.value) for e in exceptions]))
