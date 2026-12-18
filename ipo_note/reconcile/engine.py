"""Reconciliation (design v3, F9): the product's values against the bank's own working, note and exposure deck.

Every difference is found from the inputs and explained from the reference's own formulas and the product's own
calculations, in this order:

* the reference equals one of our other bases of the same quantity          -> basis difference (or lot rounding)
* a figure the working computes from cells that themselves differ          -> follows from those differences
* a cell that takes its value from the wrong cell, or equals another figure -> link error
* a number typed into the working that no source document prints           -> unsupported input
* an input left at zero or blank                                            -> unfilled input
* a whole column that repeats another column of the same table              -> copied column
* anything else                                                             -> transcription error (unexplained)

A difference small enough not to matter is reported as immaterial, with its explanation. Nothing is forced into a
category: when nothing explains a difference, the report says so. The same module drives the evaluation harness,
because "agrees" and "differs, and why" are what a held-out answer key is scored on.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from enum import Enum

from pydantic import Field

from ipo_note.calc.core import CTX
from ipo_note.calc.engine import CalcResult
from ipo_note.calc.inputs import PeriodLabel
from ipo_note.config.models import BankParams, PolicyConfig
from ipo_note.extract.base import parse_date
from ipo_note.parse.numbers import Kind, format_indian, parse_number
from ipo_note.reconcile.formula import CellRef, Evaluator, references
from ipo_note.reconcile.refmap import (
    CellItem,
    DeckRatio,
    Directors,
    NamedRows,
    PeriodRows,
    PolicyQuote,
    ReferenceMap,
    Scale,
    TableCell,
    Target,
    TextItem,
    _Section,
)
from ipo_note.reconcile.reference import ReferenceSet, SourcePages
from ipo_note.records import Frozen
from ipo_note.verify.facts import Fact, FactSet, FactStatus

ZERO = Decimal(0)


class DiffKind(str, Enum):
    AGREES = "agrees"
    IMMATERIAL = "immaterial"
    BASIS = "basis_difference"
    LOT_ROUNDING = "lot_rounding"
    CONSEQUENTIAL = "follows_from_other_differences"
    LINK_ERROR = "link_error"
    UNSUPPORTED = "unsupported_input"
    UNFILLED = "unfilled_input"
    COPIED = "copied_column"
    TRANSCRIPTION = "transcription_error"
    DESIGNATION = "designation_error"
    POLICY_MISQUOTE = "policy_misquote"
    BROKEN_TEMPLATE = "broken_template"
    MISLABELLED = "label_formula_mismatch"
    TYPED_CONSTANT = "typed_in_constant"
    INTERNAL = "internally_inconsistent"
    AS_OF = "as_of_mismatch"
    CROSS_DOCUMENT = "cross_document_difference"
    TEMPLATE_CHANGED = "template_changed"
    NOT_COMPARED = "not_compared"
    OMITTED = "omitted"

    @property
    def label(self) -> str:
        return _KIND_LABEL[self]


_KIND_LABEL = {
    DiffKind.AGREES: "Agrees", DiffKind.IMMATERIAL: "Immaterial difference", DiffKind.BASIS: "Basis difference",
    DiffKind.LOT_ROUNDING: "Not rounded to whole lots", DiffKind.CONSEQUENTIAL: "Follows from other differences",
    DiffKind.LINK_ERROR: "Link error", DiffKind.UNSUPPORTED: "Unsupported input", DiffKind.UNFILLED: "Unfilled input",
    DiffKind.COPIED: "Copied column", DiffKind.TRANSCRIPTION: "Transcription error",
    DiffKind.DESIGNATION: "Designation differs from the RHP", DiffKind.POLICY_MISQUOTE: "Policy misquoted",
    DiffKind.BROKEN_TEMPLATE: "Broken template", DiffKind.MISLABELLED: "Label and formula disagree",
    DiffKind.TYPED_CONSTANT: "Figure typed into a formula", DiffKind.INTERNAL: "Internally inconsistent",
    DiffKind.AS_OF: "Different dates", DiffKind.CROSS_DOCUMENT: "Differs between source documents",
    DiffKind.TEMPLATE_CHANGED: "Template changed", DiffKind.NOT_COMPARED: "Not compared",
    DiffKind.OMITTED: "Omitted from the reference",
}
DEFAULT_SEVERITY: dict[DiffKind, str | None] = {
    DiffKind.AGREES: None, DiffKind.IMMATERIAL: "info", DiffKind.BASIS: "minor", DiffKind.LOT_ROUNDING: "minor",
    DiffKind.CONSEQUENTIAL: "minor", DiffKind.LINK_ERROR: "major", DiffKind.UNSUPPORTED: "major",
    DiffKind.UNFILLED: "minor", DiffKind.COPIED: "major", DiffKind.TRANSCRIPTION: "major",
    DiffKind.DESIGNATION: "major", DiffKind.POLICY_MISQUOTE: "major", DiffKind.BROKEN_TEMPLATE: "major",
    DiffKind.MISLABELLED: "major", DiffKind.TYPED_CONSTANT: "info", DiffKind.INTERNAL: "minor",
    DiffKind.AS_OF: "minor", DiffKind.CROSS_DOCUMENT: "info", DiffKind.TEMPLATE_CHANGED: "major",
    DiffKind.NOT_COMPARED: "info", DiffKind.OMITTED: "minor",
}
_RANK = {"major": 0, "minor": 1, "info": 2}
SOURCE_LABEL = {"working": "reference working", "note": "reference note", "deck": "exposure deck",
                "documents": "source documents"}


class Comparison(Frozen):
    item_id: str
    label: str
    source: str  # working | note | deck | documents
    doc_id: str | None = None
    locator: str
    reference: str  # as printed or stored
    reference_value: Decimal | None = None  # in the product's unit
    ours_ref: str | None = None
    ours_value: Decimal | None = None
    ours: str = ""  # shown in the reference's unit
    difference: Decimal | None = None  # reference minus ours, in the product's unit
    kind: DiffKind
    severity: str | None = None
    explanation: str
    matched: str | None = None  # the quantity of ours the reference value equals, when it is not `ours_ref`
    corrected: str | None = None  # what the reference gives once the cause is corrected
    causes: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    group: str = ""  # comparisons that make one finding (a copied column, the directors list)

    @property
    def differs(self) -> bool:
        return self.kind not in (DiffKind.AGREES, DiffKind.NOT_COMPARED)


class ReconciliationReport(Frozen):
    template: str
    map_sha256: str | None = None
    documents: tuple[str, ...] = ()
    comparisons: tuple[Comparison, ...] = ()
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")

    @property
    def values(self) -> list[Comparison]:
        """Values read from the bank's reference and compared with ours (cells, text, tables, directors); not the
        scans of the reference itself (its template, its own contradictions) or source documents against each other."""
        return [c for c in self.comparisons if not c.item_id.startswith(("integrity.", "consistency.", "cross."))]

    @property
    def agreed(self) -> int:
        return sum(1 for c in self.values if c.kind is DiffKind.AGREES)

    @property
    def differing(self) -> list[Comparison]:
        return [c for c in self.comparisons if c.differs]

    @property
    def by_kind(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for c in self.comparisons:
            counts[c.kind.value] = counts.get(c.kind.value, 0) + 1
        return counts

    @property
    def skipped(self) -> list[Comparison]:
        return [c for c in self.values if c.kind in (DiffKind.NOT_COMPARED, DiffKind.TEMPLATE_CHANGED)]

    @property
    def headline(self) -> str:
        values = [c for c in self.values if c.kind not in (DiffKind.NOT_COMPARED, DiffKind.TEMPLATE_CHANGED)]
        differ = [c for c in values if c.differs]
        scans = [c for c in self.comparisons if c.item_id.startswith(("integrity.", "consistency."))]
        cross = [c for c in self.comparisons if c.item_id.startswith("cross.")]
        major = sum(1 for c in differ + scans if c.severity == "major")
        text = (f"{len(values)} values compared with the bank's reference: {len(values) - len(differ)} agree, "
                f"{len(differ)} differ")
        if scans:
            text += f"; {len(scans)} finding{'s' if len(scans) != 1 else ''} on the reference documents themselves"
        if self.skipped:
            text += f"; {len(self.skipped)} not compared"
        text += f" ({major} major)" if major else ""
        if cross:
            apart = sum(1 for c in cross if c.kind is DiffKind.CROSS_DOCUMENT)
            text += (f". The rating rationale's key financials differ from the RHP beyond rounding in {apart} of "
                     f"{len(cross)} figures")
        return text


# ------------------------------------------------------------------------------------------ our values


@dataclass(frozen=True)
class Ours:
    ref: str
    value: Decimal | None
    unit: str | None
    name: str
    why: str | None = None  # why the value is not available
    not_applicable: bool = False  # the source prints NA or a dash
    evidence: tuple[str, ...] = ()
    formula: str | None = None
    text: str | None = None


def _cite(fact: Fact | None) -> tuple[str, ...]:
    if fact is None or fact.chosen is None:
        return ()
    citation = fact.chosen.record.citation
    if citation is None:
        return (fact.chosen.doc_id,)
    page = citation.printed_page or citation.pdf_page
    return (f"{citation.document_id} p.{page}" if page else citation.document_id,)


def _period_of(label: str) -> PeriodLabel | None:
    return PeriodLabel.parse(label)


@dataclass
class _Ctx:
    facts: FactSet
    calc: CalcResult
    bank: BankParams
    policy: PolicyConfig
    board: str
    refs: ReferenceSet
    lot: Decimal | None
    company: str | None
    out: list[Comparison] = field(default_factory=list)
    cell_items: dict[CellRef, CellItem] = field(default_factory=dict)  # working cells the map names
    kinds: dict[CellRef, DiffKind] = field(default_factory=dict)  # each mapped cell's own classification

    # ---------------------------------------------------------------- resolution

    def resolve(self, spec: str) -> Ours:
        prefix, _, rest = spec.partition(":") if re.match(r"^(metric|fact|bank|policy):", spec) else ("metric", "", spec)
        if prefix == "fact":
            return self._fact(rest)
        if prefix == "bank":
            return self._bank(rest)
        if prefix == "policy":
            return self._policy(rest)
        return self._metric(rest)

    def _metric(self, metric_id: str) -> Ours:
        record = self.calc.metrics.get(metric_id)
        if record is None:
            return Ours(metric_id, None, None, metric_id, why="is not calculated in this run")
        if not record.usable:
            return Ours(metric_id, None, record.unit, record.name, why=(record.note or record.status.value),
                        formula=record.formula)
        refs = tuple(dict.fromkeys(i.ref for i in record.inputs if i.ref and not i.ref.startswith("constant.")))[:4]
        return Ours(metric_id, record.value, record.unit, record.name, evidence=refs, formula=record.formula)

    def fact_key(self, key: str) -> str | None:
        """'rhp.net_worth@latest_fy' -> the key of the latest fiscal year; other keys are returned unchanged."""
        base, sep, selector = key.partition("@")
        if not sep or selector not in ("latest_fy", "prev_fy", "latest"):
            return key
        periods = [(p, lbl) for lbl in self.facts.by_period(base) if (p := _period_of(lbl)) is not None]
        if selector == "latest":
            chosen = sorted(periods, key=lambda x: (x[0].end, x[0].months or 0))
        else:
            chosen = sorted([x for x in periods if x[0].fiscal_year], key=lambda x: x[0].end)
            if selector == "prev_fy":
                chosen = chosen[:-1]
        return f"{base}@{chosen[-1][1]}" if chosen else None

    def _fact(self, key: str) -> Ours:
        resolved = self.fact_key(key)
        if resolved is None:
            return Ours(f"fact:{key}", None, None, key, why="no period of this field was found in the documents")
        ref = f"fact:{resolved}"
        fact = self.facts.get(resolved)
        name = resolved
        if fact is None:
            return Ours(ref, None, None, name, why="not found in any document")
        if fact.chosen is not None:
            name = fact.chosen.record.name or resolved
        if fact.status is FactStatus.NOT_APPLICABLE:
            return Ours(ref, None, fact.unit, name, why="printed as not applicable in the source",
                        not_applicable=True, evidence=_cite(fact))
        if not fact.usable:
            return Ours(ref, None, fact.unit, name, why=f"is {fact.status.value.replace('_', ' ')}",
                        evidence=_cite(fact))
        value = fact.value
        if isinstance(value, Decimal) and not isinstance(value, bool):
            return Ours(ref, value, fact.unit, name, evidence=_cite(fact))
        return Ours(ref, None, fact.unit, name, text=None if value is None else str(value), evidence=_cite(fact),
                    why="is not a number")

    def _bank(self, path: str) -> Ours:
        node: object = self.bank
        for part in path.split("."):
            node = getattr(node, part, None)
            if node is None:
                return Ours(f"bank:{path}", None, None, path, why="is not a bank parameter")
        label = path.split(".")[-1].replace("_", " ")
        evidence = (f"bank parameters as of {self.bank.as_of.isoformat()}",)
        if isinstance(node, Decimal):
            return Ours(f"bank:{path}", node, "rupee", f"bank {label}", evidence=evidence)
        if isinstance(node, date):
            return Ours(f"bank:{path}", None, "date", f"bank {label}", text=node.isoformat(), evidence=evidence)
        return Ours(f"bank:{path}", None, None, label, why="is not a number")

    def _policy(self, path: str) -> Ours:
        test_id, _, param = path.partition(".")
        for board in (self.board, *[b for b in self.policy.boards if b != self.board]):
            for test in self.policy.tests_for(board):  # type: ignore[arg-type]
                if test.id == test_id:
                    value = getattr(test, param or "years", None)
                    if isinstance(value, int | Decimal) and not isinstance(value, bool):
                        page = getattr(test, "page", None)
                        return Ours(f"policy:{path}", Decimal(value), "years" if "year" in param else None,
                                    f"{test.title} ({test.id})", evidence=(f"policy p.{page}",) if page else ())
        return Ours(f"policy:{path}", None, None, path, why="is not in the policy")

    # ---------------------------------------------------------------- search

    def quantities(self, unit: str | None) -> Iterable[tuple[str, str, Decimal]]:
        """Every usable number of ours in one unit: (ref, name, value)."""
        for mid, record in self.calc.metrics.items():
            if record.usable and record.unit == unit and record.value is not None:
                yield mid, record.name, record.value
        for key, fact in self.facts.facts.items():
            if fact.usable and fact.unit == unit and isinstance(fact.value, Decimal) and not isinstance(fact.value, bool):
                yield f"fact:{key}", (fact.chosen.record.name if fact.chosen else key), fact.value


# ------------------------------------------------------------------------------------------ formatting


def _places(*values: Decimal | None, minimum: int = 2, maximum: int = 6) -> int:
    """Enough decimals to show the given (scaled) differences."""
    places = minimum
    for value in values:
        if value is None or value == 0:
            continue
        magnitude = abs(value)
        if magnitude < 1:
            places = max(places, min(maximum, -math.floor(math.log10(float(magnitude))) + 1))
    return places


def show(value: Decimal | None, unit: str | None, scale: Scale = Scale.UNIT, places: int | None = None) -> str:
    if value is None:
        return "not available"
    shown = value / scale.factor if scale is not Scale.FRACTION else value
    digits = 2 if places is None else places
    if unit == "shares" and scale in (Scale.LAKH, Scale.CRORE, Scale.MILLION):
        return f"{format_indian(shown, digits)}{scale.suffix} shares"
    if unit == "shares" or (unit is None and shown == shown.to_integral_value() and abs(shown) >= 1000):
        return f"{format_indian(shown, 0)}{' shares' if unit == 'shares' else ''}"
    if unit == "percent":
        return f"{format_indian(shown, digits)}%"
    if unit in ("multiple", "times"):
        return f"{format_indian(shown, digits)}x"
    if unit == "rupee_per_share":
        return f"₹{format_indian(shown, digits)}"
    if unit == "years":
        return f"{shown.normalize():f} years"
    if unit == "rupee" and scale is Scale.UNIT:
        return f"₹{format_indian(shown, digits)}"
    return f"{format_indian(shown, digits)}{scale.suffix}"


def cell_text(raw: Decimal, scale: Scale = Scale.UNIT) -> str:
    """A stored cell value as a reader would want it: binary noise rounded off, fractions as percentages."""
    value = raw * 100 if scale is Scale.FRACTION else raw
    rounded = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP).normalize()
    decimals = max(0, -rounded.as_tuple().exponent)  # type: ignore[operator]
    return format_indian(rounded, decimals) + ("%" if scale is Scale.FRACTION else "")


def _decimals(text: str) -> int:
    match = re.search(r"\.(\d+)", text)
    return len(match.group(1)) if match else 0


_NUMBER = re.compile(r"\(?-?\s*(?:₹|Rs\.?)?\s*\d[\d,]*(?:\.\d+)?\s*%?\)?")


def first_number(text: str | None) -> tuple[Decimal | None, str, bool]:
    """(value, the token read, printed as not applicable) for the first number in a piece of text."""
    if text is None:
        return None, "", False
    stripped = text.strip()
    parsed = parse_number(stripped)
    if parsed.kind is Kind.NULL:
        return None, stripped, bool(stripped)
    if parsed.ok:
        return parsed.value, stripped, False
    match = _NUMBER.search(stripped)
    if match is None:
        return None, stripped, False
    token = match.group(0).strip()
    parsed = parse_number(token)
    return (parsed.value, token, False) if parsed.ok else (None, token, False)


def _norm_name(text: str) -> str:
    text = re.sub(r"['’‘`´]", "", text)  # D'Souza and D’Souza are one name
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9 ]", " ", text.lower())
    text = re.sub(r"\b(limited|ltd|private|pvt|the|india|and|mr|ms|mrs|dr)\b", " ", text)
    return " ".join(text.split())


def same_name(a: str, b: str) -> bool:
    na, nb = _norm_name(a), _norm_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = set(na.split()), set(nb.split())
    if min(len(ta), len(tb)) >= 2 and (ta <= tb or tb <= ta):
        return True
    return difflib.SequenceMatcher(None, na, nb).ratio() >= 0.9


# ------------------------------------------------------------------------------------------ core comparison


@dataclass
class _Probe:
    """One reference number about to be compared."""

    item_id: str
    label: str
    source: str
    doc_id: str | None
    locator: str
    reference: str  # as printed
    value: Decimal | None  # in the product's unit; None for blank
    target: Target
    section: _Section
    not_applicable: bool = False
    cell: CellRef | None = None  # working cells: for formula tracing and link detection
    group: str = ""


def _alternatives(ctx: _Ctx, target: Target, ours: Ours) -> list[Ours]:
    """The same quantity on our other bases: listed in the map, and the other #basis variants of the metric."""
    specs = list(target.also)
    base, sep, basis = ours.ref.partition("#")
    if not ours.ref.startswith(("fact:", "bank:", "policy:")):
        for mid in ctx.calc.metrics:
            if mid != ours.ref and mid.partition("#")[0] == base and (sep or "#" in mid) and mid not in specs:
                specs.append(mid)
    resolved = [ctx.resolve(s) for s in specs]
    return [o for o in resolved if o.value is not None]


def _severity(target: Target | None, kind: DiffKind) -> str | None:
    if kind is DiffKind.AGREES:
        return None
    if target is not None and target.severity is not None and kind not in (DiffKind.NOT_COMPARED,
                                                                            DiffKind.TEMPLATE_CHANGED):
        return target.severity
    return DEFAULT_SEVERITY[kind]


def _make(probe: _Probe, ours: Ours, kind: DiffKind, explanation: str, *, matched: str | None = None,
          corrected: str | None = None, causes: Sequence[str] = (), severity: str | None = None) -> Comparison:
    scale = probe.target.scale
    diff = None
    if probe.value is not None and ours.value is not None:
        with localcontext(CTX):
            diff = probe.value - ours.value
    places = min(4, max(2, _decimals(probe.reference)))
    if kind is not DiffKind.AGREES:  # show enough decimals to see the difference
        places = min(6, max(places, _places(None if diff is None else diff / scale.factor)))
    return Comparison(
        item_id=probe.item_id, label=probe.label, source=probe.source, doc_id=probe.doc_id, locator=probe.locator,
        reference=probe.reference or "blank", reference_value=probe.value, ours_ref=ours.ref, ours_value=ours.value,
        ours=show(ours.value, ours.unit, scale, places) if ours.value is not None else (
            "NA in the source" if ours.not_applicable else "not available"),
        difference=diff, kind=kind, severity=severity or _severity(probe.target, kind), explanation=explanation,
        matched=matched, corrected=corrected, causes=tuple(causes), evidence=ours.evidence,
        group=probe.group or probe.item_id)


def _within(a: Decimal, b: Decimal, tolerance: Decimal) -> bool:
    with localcontext(CTX):
        return abs(a - b) <= tolerance


def compare_number(ctx: _Ctx, probe: _Probe, ours: Ours) -> Comparison:
    target, section = probe.target, probe.section
    factor = target.scale.factor if target.scale is not Scale.FRACTION else Decimal(1)
    tolerance = (target.tolerance if target.tolerance is not None else section.tolerance) * factor
    immaterial = (target.immaterial if target.immaterial is not None else section.immaterial) * factor
    ref_text = probe.reference or "blank"
    if ours.value is None:
        if ours.not_applicable:
            if probe.value is None:
                return _make(probe, ours, DiffKind.AGREES, "Both show the value as not applicable.")
            return _make(probe, ours, DiffKind.TRANSCRIPTION,
                         f"The source prints 'NA' here ({', '.join(ours.evidence) or 'source'}); "
                         f"the reference shows {ref_text}.")
        why = (ours.why or "is not available").split(";")[0].removeprefix("not computed: ")
        return _make(probe, ours, DiffKind.NOT_COMPARED,
                     f"Not compared: our {_lower_first(ours.name)} is not available ({why}).")
    if probe.value is None and probe.not_applicable:
        return _make(probe, ours, DiffKind.TRANSCRIPTION,
                     f"The reference shows {ref_text}, but the source gives {show(ours.value, ours.unit, target.scale)}.")
    ours_text = show(ours.value, ours.unit, target.scale, max(2, min(4, _decimals(ref_text))))
    if probe.value is None or (probe.value == 0 and not _within(ours.value, ZERO, tolerance)):
        state = "leaves this blank" if probe.value is None else "holds 0"
        return _make(probe, ours, DiffKind.UNFILLED,
                     f"The reference {state}; {_origin(ours)} is {ours_text}.")
    if _within(probe.value, ours.value, tolerance):
        return _make(probe, ours, DiffKind.AGREES, "Agrees.")

    lots = _not_whole_lots(ctx, probe)
    diff = probe.value - ours.value
    material = abs(diff) > immaterial
    places = min(6, max(2, min(4, _decimals(ref_text)), _places(diff / factor)))
    alts = [a for a in _alternatives(ctx, target, ours) if _within(probe.value, a.value or ZERO, tolerance)]
    if alts:
        alt = alts[0]
        same = alt.formula is not None and alt.formula == ours.formula  # one formula, different inputs
        text = (f"The reference equals {_phrase(alt)}. "
                f"{_cap(_phrase(ours, formula=not same))}"
                + (", the same formula applied to the product's inputs," if same else "")
                + f" is {show(ours.value, ours.unit, target.scale, places)}."
                + (f" {lots}" if lots else ""))
        if not material:
            return _make(probe, ours, DiffKind.IMMATERIAL,
                         text + f" The difference, {show(abs(diff), ours.unit, target.scale, places)}, is immaterial.",
                         matched=alt.ref)
        return _make(probe, ours, DiffKind.LOT_ROUNDING if lots else DiffKind.BASIS, text, matched=alt.ref)
    if probe.cell is not None:
        link = _link_error(ctx, probe, ours)
        if link is not None:
            return link
    if not material:
        return _make(probe, ours, DiffKind.IMMATERIAL,
                     f"Differs from {_origin(ours)} ({ours_text}) by "
                     f"{show(abs(diff), ours.unit, target.scale, places)}, which is immaterial.")
    found = _equals_other(ctx, probe, ours, tolerance)
    if found is not None:
        ref, name = found
        return _make(probe, ours, DiffKind.LINK_ERROR,
                     f"The reference figure equals our {name.lower()} ({ref}), not the {ours.name.lower()}, which is "
                     f"{ours_text}.", matched=ref)
    if probe.cell is not None and _is_input(ctx, probe.cell) and ctx.refs.sources:
        hit = find_in_sources(ctx.refs.sources, probe.value, target.scale, ours.unit)
        if hit is None:
            searched = _join(list(dict.fromkeys(s.label for s in ctx.refs.sources)))
            return _make(probe, ours, DiffKind.UNSUPPORTED,
                         f"{ref_text}{target.scale.suffix} is typed into the working and is printed in none of the "
                         f"source documents (searched: {searched}). {_cap(_origin(ours))} gives {ours_text}.")
    if lots:
        return _make(probe, ours, DiffKind.LOT_ROUNDING, f"{lots} Our figure is {ours_text}.")
    return _make(probe, ours, DiffKind.TRANSCRIPTION,
                 f"Differs from {_origin(ours)} ({ours_text}); no basis or link explains the difference.")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _lower_first(text: str) -> str:
    """'Grey-market premium' -> 'grey-market premium', but 'RHP' and 'P/E' keep their capitals."""
    first = text.split(" ", 1)[0]
    return text if len(first) > 1 and (first[1:2].isupper() or "/" in first) else text[:1].lower() + text[1:]


def _origin(ours: Ours) -> str:
    if ours.ref.startswith(("fact:", "bank:", "policy:")):
        where = f" ({', '.join(ours.evidence[:2])})" if ours.evidence else ""
        return f"the source's {_lower_first(ours.name)}{where}"
    return f"our {_lower_first(ours.name)}{_from(ours)}"


def _phrase(o: Ours, *, formula: bool = True) -> str:
    """One of our figures named in a sentence: 'our P/E at the cap on the template basis (price ÷ EPS)' or
    'the source's diluted EPS (RHP-85e1fde8 p.89)'."""
    if o.ref.startswith(("fact:", "bank:", "policy:")):
        where = ", ".join(o.evidence[:2])
        return f"the source's {_lower_first(o.name)}" + (f" ({where})" if where else "")
    return f"our {_lower_first(o.name)} on the {_basis_tag(o.ref)}" + (f" ({o.formula})" if o.formula and formula
                                                                       else "")


_DOC_NAMES = {"RHP": "the RHP", "DRHP": "the DRHP", "PROS": "the prospectus", "NSEINFO": "the exchange's issue page",
              "NSEPARAM": "the post-anchor parameters", "ANCHOR": "the anchor letter", "AD": "the price band ad",
              "RATING": "the rating rationale", "POLICY": "the policy"}


def _from(o: Ours) -> str:
    """'from the anchor letter and the post-anchor parameters', read from the documents behind a calculation."""
    docs = []
    for ref in o.evidence:
        prefix = ref.split("-", 1)[0].split(":", 1)[0]
        name = _DOC_NAMES.get(prefix)
        if name and name not in docs:
            docs.append(name)
    return f" (from {_join(docs)})" if docs else ""


def _basis_tag(ref: str) -> str:
    if ref.startswith(("fact:", "bank:", "policy:")):
        return "source"
    _, _, basis = ref.partition("#")
    return {"template": "template basis", "standard": "standard basis", "alone": "basis of this application alone",
            "with_existing": "basis including existing holdings"}.get(basis, "standard basis")


def _not_whole_lots(ctx: _Ctx, probe: _Probe) -> str | None:
    if not probe.target.whole_lots or ctx.lot is None or ctx.lot <= 0 or probe.value is None:
        return None
    lots = probe.value / ctx.lot
    if lots == lots.to_integral_value():
        return None
    return (f"{format_indian(probe.value, 0)} shares is not a whole number of lots of {format_indian(ctx.lot, 0)} "
            f"({format_indian(lots, 2)} lots).")


def _equals_other(ctx: _Ctx, probe: _Probe, ours: Ours, tolerance: Decimal) -> tuple[str, str] | None:
    """A significant reference figure that equals a different quantity of ours: the reference picked the wrong one."""
    value = probe.value
    if value is None or value == 0:
        return None
    scaled = abs(value / probe.target.scale.factor) if probe.target.scale is not Scale.FRACTION else abs(value)
    digits = len(re.sub(r"[^0-9]", "", f"{scaled.normalize():f}").lstrip("0"))
    if digits < 4:
        return None  # a short number equals something by chance too easily
    skip = {ours.ref, *probe.target.also}
    for ref, name, other in ctx.quantities(ours.unit):
        if ref in skip or ref.partition("#")[0] == ours.ref.partition("#")[0]:
            continue
        if _within(value, other, tolerance):
            return ref, name
    return None


# ------------------------------------------------------------------------------------------ the working


def _is_input(ctx: _Ctx, cell: CellRef) -> bool:
    wb = ctx.refs.working
    return wb is not None and not wb.formula(cell) and isinstance(wb.value(cell), Decimal)


_BARE_LINK = re.compile(r"^=?\s*\+?\s*((?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?\$?([A-Z]{1,3})\$?(\d+)\s*$")


def _link_error(ctx: _Ctx, probe: _Probe, ours: Ours) -> Comparison | None:
    wb = ctx.refs.working
    assert wb is not None and probe.cell is not None
    formula = wb.formula(probe.cell)
    match = _BARE_LINK.match(formula or "")
    if match is None:
        return None
    sheet = match.group(1)[:-1].strip("'").replace("''", "'") if match.group(1) else probe.cell.sheet
    source = CellRef(sheet, f"{match.group(2)}{match.group(3)}")
    label = wb.row_label(source) or "no label"
    mapped = ctx.cell_items.get(source)
    if mapped is not None and mapped.ours != probe.target.ours:
        other = ctx.resolve(mapped.ours)
        nil = ours.value == 0
        return _make(probe, ours, DiffKind.LINK_ERROR,
                     f"The cell takes its value from {source.ref} ('{label}'), which holds the "
                     f"{_lower_first(other.name)}, not the {_lower_first(ours.name)}"
                     + (f", which is nil{_from(ours)}." if nil else
                        f". {_cap(_origin(ours))} is {show(ours.value, ours.unit, probe.target.scale)}."),
                     matched=other.ref)
    found = _equals_other(ctx, probe, ours, (probe.target.tolerance or probe.section.tolerance)
                          * probe.target.scale.factor)
    if found is not None:
        ref, name = found
        return _make(probe, ours, DiffKind.LINK_ERROR,
                     f"The cell takes its value from {source.ref} ('{label}'), which equals our {name.lower()}, not "
                     f"the {ours.name.lower()} ({show(ours.value, ours.unit, probe.target.scale)}).", matched=ref)
    return None


def _cell_probe(ctx: _Ctx, item: CellItem | PolicyQuote, section: _Section) -> tuple[CellRef | None, str | None]:
    """The cell an item names, or why it cannot be read (a changed template)."""
    wb = ctx.refs.working
    assert wb is not None
    try:
        wanted = CellRef.parse(item.at)
    except ValueError as exc:
        return None, str(exc)
    at = wb.resolve(wanted)
    if at is None:
        return None, f"the working has no sheet named '{wanted.sheet}'"
    pattern = getattr(item, "row_label", None)
    if pattern:
        labels = wb.row_labels(at)
        if not any(re.search(pattern, label, re.IGNORECASE) for label in labels):
            shown = labels[0] if labels else "nothing"
            return None, f"the row of {at.ref} is labelled {shown!r}, not /{pattern}/: the template has changed"
    return at, None


def _template_changed(item_id: str, label: str, source: str, doc_id: str | None, locator: str, why: str) -> Comparison:
    return Comparison(item_id=item_id, label=label, source=source, doc_id=doc_id, locator=locator, reference="-",
                      kind=DiffKind.TEMPLATE_CHANGED, severity=DEFAULT_SEVERITY[DiffKind.TEMPLATE_CHANGED],
                      explanation=f"Not compared: {why}. Update the reference map for this template.",
                      group="template_changed")


def _working_cells(ctx: _Ctx, items: Sequence[CellItem], section: _Section) -> None:
    wb = ctx.refs.working
    assert wb is not None
    results: dict[CellRef, Comparison] = {}
    probes: dict[CellRef, tuple[_Probe, Ours]] = {}
    for item in items:
        at, why = _cell_probe(ctx, item, section)
        if at is None:
            ctx.out.append(_template_changed(item.id, item.label, "working", wb.doc_id, item.at, why or "unreadable"))
            continue
        raw = wb.value(at)
        cell = wb.cell(at)
        not_applicable = False
        if isinstance(raw, str) and (cell is not None and cell.kind == "e" or raw.startswith("#")):
            ctx.out.append(Comparison(
                item_id=item.id, label=item.label, source="working", doc_id=wb.doc_id, locator=str(at), reference=raw,
                kind=DiffKind.BROKEN_TEMPLATE, severity=_severity(item, DiffKind.BROKEN_TEMPLATE),
                explanation=f"The cell shows {raw}: its formula ({cell.formula if cell else '?'}) is broken.",
                group=item.id))
            continue
        if isinstance(raw, Decimal) and not isinstance(raw, bool):
            number: Decimal | None = raw
            shown = cell_text(raw, item.scale)
        else:
            number, shown, not_applicable = first_number(raw if isinstance(raw, str) else None)
        value = None if number is None else number * item.scale.factor
        probe = _Probe(item.id, item.label, "working", wb.doc_id, str(at), shown, value, item, section,
                       not_applicable=not_applicable, cell=at)
        ours = ctx.resolve(item.ours)
        result = compare_number(ctx, probe, ours)
        results[at] = result
        probes[at] = (probe, ours)
    _trace_consequences(ctx, results, probes)
    ctx.out.extend(results.values())


def _trace_consequences(ctx: _Ctx, results: dict[CellRef, Comparison], probes: dict[CellRef, tuple[_Probe, Ours]]) -> None:
    """A computed cell that differs because cells it is built from differ is reported as following from them."""
    wb = ctx.refs.working
    assert wb is not None
    evaluator = Evaluator(wb.formula, wb.value)
    unexplained = (DiffKind.TRANSCRIPTION, DiffKind.LINK_ERROR, DiffKind.UNSUPPORTED)
    for at, result in list(results.items()):
        if result.kind not in unexplained or not wb.formula(at) or _BARE_LINK.match(wb.formula(at) or ""):
            continue
        causes: list[CellRef] = []
        broken: list[CellRef] = []
        stack, seen = list(references(wb.formula(at) or "", at.sheet)), {at}
        while stack and len(seen) < 400:
            ref = stack.pop()
            if ref in seen:
                continue
            seen.add(ref)
            if ref in results:
                if results[ref].differs and results[ref].kind is not DiffKind.IMMATERIAL:
                    causes.append(ref)
                continue  # a mapped cell is checked on its own; do not look behind it
            formula = wb.formula(ref)
            value = wb.value(ref)
            if isinstance(value, str) and value.startswith("#"):
                broken.append(ref)
            if formula:
                stack.extend(references(formula, ref.sheet))
        if not causes and not broken:
            continue
        probe, ours = probes[at]
        names = [f"{c.ref} ({_lower_first(results[c].label)}: {results[c].kind.label.lower()})" for c in sorted(causes)]
        names += [f"{b.ref} (shows {wb.value(b)})" for b in sorted(broken)]
        corrected = _corrected(ctx, evaluator, at, causes, probes, probe.target.scale)
        severity = min((results[c].severity or "info" for c in causes), key=lambda s: _RANK.get(s, 3),
                       default=_severity(probe.target, DiffKind.CONSEQUENTIAL))
        text = (f"{probe.label} is computed from cells that differ: {'; '.join(names)}."
                + (f" {corrected}" if corrected else "")
                + f" Our figure is {show(ours.value, ours.unit, probe.target.scale)}"
                + (f" ({ours.formula})." if ours.formula else "."))
        results[at] = _make(probe, ours, DiffKind.CONSEQUENTIAL, text, corrected=corrected,
                            causes=[str(c) for c in sorted(causes)], severity=probe.target.severity or severity)


def _corrected(ctx: _Ctx, evaluator: Evaluator, at: CellRef, causes: list[CellRef],
               probes: dict[CellRef, tuple[_Probe, Ours]], scale: Scale) -> str | None:
    """What the working's own formula gives once the differing cells hold our values."""
    def ours_in_reference_units(ref: CellRef) -> Decimal | None:
        probe, ours = probes[ref]
        if ours.value is None:
            return None
        factor = probe.target.scale.factor if probe.target.scale is not Scale.FRACTION else Decimal(100)
        return ours.value / factor

    parts: list[str] = []
    links = [c for c in causes if ctx.kinds.get(c) is DiffKind.LINK_ERROR]
    scenarios: list[tuple[str, list[CellRef]]] = []
    if links and len(links) < len(causes):
        scenarios.append(("with only the link" + ("s" if len(links) > 1 else "") + " corrected", links))
    scenarios.append(("with " + ("both" if len(causes) == 2 else "all" if len(causes) > 2 else "that cell")
                      + " corrected to our values", causes))
    for label, cells in scenarios:
        overrides = {}
        for c in cells:
            value = ours_in_reference_units(c)
            if value is None:
                break
            overrides[c] = value
        else:
            result = evaluator.evaluate(at, overrides)
            if result is not None:
                shown = result * 100 if scale is Scale.FRACTION else result
                parts.append(f"{label}, the working's own formula gives {format_indian(shown, 2)}"
                             f"{'%' if scale is Scale.FRACTION else ''}")
    if not parts:
        return None
    text = "; ".join(parts)
    return text[:1].upper() + text[1:] + "."


def _policy_quotes(ctx: _Ctx, items: Sequence[PolicyQuote], section: _Section) -> None:
    wb = ctx.refs.working
    assert wb is not None
    for item in items:
        at, why = _cell_probe(ctx, item, section)
        if at is None:
            ctx.out.append(_template_changed(item.id, item.label, "working", wb.doc_id, item.at, why or "unreadable"))
            continue
        raw = wb.value(at)
        text = raw if isinstance(raw, str) else ("" if raw is None else str(raw))
        match = re.search(r"(\d+)\s*(?:\w+\s+){0,2}?(?:financial\s+|fiscal\s+)?years?", text, re.IGNORECASE)
        ours = ctx.resolve(f"policy:{item.test}.{item.param}")
        probe = _Probe(item.id, item.label, "working", wb.doc_id, str(at), text, None,
                       Target(ours=f"policy:{item.test}.{item.param}"), section, cell=at)
        if ours.value is None:
            ctx.out.append(_make(probe, ours, DiffKind.NOT_COMPARED, f"Not compared: policy rule {item.test} "
                                                                     f"{ours.why or 'not found'}."))
            continue
        if match is None:
            ctx.out.append(_make(probe, ours, DiffKind.NOT_COMPARED,
                                 f"The working's text ('{text}') states no number of years to compare."))
            continue
        quoted = Decimal(match.group(1))
        probe.value = quoted
        if quoted == ours.value:
            ctx.out.append(_make(probe, ours, DiffKind.AGREES, "Agrees with the policy."))
            continue
        matches = []
        for board, tests in ctx.policy.boards.items():
            for test in tests:
                for attr in ("years", "tech_led_years"):
                    value = getattr(test, attr, None)
                    if isinstance(value, int) and not isinstance(value, bool) and Decimal(value) == quoted and \
                            getattr(test, "kind", None) == getattr(_test(ctx, item.test), "kind", None):
                        variant = "the technology-led variant of " if attr == "tech_led_years" else ""
                        matches.append(f"{variant}{test.id} ({board})")
        rule = _test(ctx, item.test)
        tech = getattr(rule, "tech_led_years", None)
        text_rule = f"{ours.value.normalize():f} years" + (f" ({tech} for technology-led companies)" if tech else "")
        outcome = ""
        streak = ctx.calc.value("fin.profitable_years")
        if streak is not None and streak >= max(quoted, ours.value):
            outcome = (f" The company has {streak.normalize():f} consecutive profitable years, so the policy result is "
                       "the same either way; the quotation must still be corrected.")
        explanation = (f"The working quotes {quoted.normalize():f} years. The policy "
                       f"({', '.join([item.test, *ours.evidence])}) requires {text_rule} for a {ctx.board} issue."
                       + (f" {quoted.normalize():f} years is the rule for {_join(matches)}." if matches else "")
                       + outcome)
        ctx.out.append(_make(probe, ours, DiffKind.POLICY_MISQUOTE, explanation))


def _join(items: Sequence[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _test(ctx: _Ctx, test_id: str):  # type: ignore[no-untyped-def]
    for tests in ctx.policy.boards.values():
        for test in tests:
            if test.id == test_id:
                return test
    return None


def _working_text(ctx: _Ctx, item: TextItem, section: _Section) -> None:
    wb = ctx.refs.working
    assert wb is not None
    if item.at is None:
        ctx.out.append(_template_changed(item.id, item.label, "working", wb.doc_id, "-", "a working text item needs a cell"))
        return
    at = wb.resolve(CellRef.parse(item.at))
    raw = None if at is None else wb.value(at)
    _text_values(ctx, item, section, "working", wb.doc_id, str(at or item.at), raw if isinstance(raw, str) else None)


def _text_values(ctx: _Ctx, item: TextItem, section: _Section, source: str, doc_id: str | None, locator: str,
                 text: str | None) -> None:
    if text is None:
        ctx.out.append(_template_changed(item.id, item.label, source, doc_id, locator, "the text was not found"))
        return
    match = re.search(item.pattern, text, re.IGNORECASE | re.MULTILINE)
    if match is None:
        ctx.out.append(_template_changed(item.id, item.label, source, doc_id, locator,
                                         "the text does not match the pattern"))
        return
    for spec in item.values:
        raw = match.group(spec.group)
        number, token, na = first_number(raw)
        value = None if number is None else number * spec.scale.factor
        probe = _Probe(f"{item.id}.{spec.group}", f"{item.label} ({spec.group.replace('_', ' ')})", source, doc_id,
                       locator, token or (raw or ""), value, spec, section, not_applicable=na, group=item.id)
        ctx.out.append(compare_number(ctx, probe, ctx.resolve(spec.ours)))


# ------------------------------------------------------------------------------------------ the note


def _table(ctx: _Ctx, item: TableCell | NamedRows | PeriodRows | Directors | TextItem):  # type: ignore[no-untyped-def]
    note = ctx.refs.note
    assert note is not None and item.table is not None
    return note.find_table(item.table.header, item.table.heading)


def _column(header: Sequence[str], pattern: str) -> int | None:
    for i, cell in enumerate(header):
        if re.search(pattern, cell, re.IGNORECASE):
            return i
    return None


def _table_locator(table, row: str | None = None, column: str | None = None) -> str:  # type: ignore[no-untyped-def]
    where = f"note table {table.index + 1}" + (f" ('{table.heading[:40]}')" if table.heading else "")
    if row:
        where += f", row '{row[:40]}'"
    if column:
        where += f", column '{column[:30]}'"
    return where


def _note_cells(ctx: _Ctx, items: Sequence[TableCell], section: _Section) -> None:
    note = ctx.refs.note
    assert note is not None
    for item in items:
        table = _table(ctx, item)
        if table is None:
            ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, "-", "the table was not found"))
            continue
        col = _column(table.rows[0], item.column)
        row = next((r for r in table.rows[1:] if r and re.search(item.row, r[0], re.IGNORECASE)), None)
        if col is None or row is None or col >= len(row):
            ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, _table_locator(table),
                                             "the row or column was not found"))
            continue
        number, token, na = first_number(row[col])
        value = None if number is None else number * item.scale.factor
        probe = _Probe(item.id, item.label, "note", note.doc_id, _table_locator(table, row[0], table.rows[0][col]),
                       token or row[col], value, item, section, not_applicable=na)
        ctx.out.append(compare_number(ctx, probe, ctx.resolve(item.ours)))


def _note_text(ctx: _Ctx, item: TextItem, section: _Section) -> None:
    note = ctx.refs.note
    assert note is not None
    if item.table is None:
        _text_values(ctx, item, section, "note", note.doc_id, "note text", note.text)
        return
    table = _table(ctx, item)
    if table is None:
        ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, "-", "the table was not found"))
        return
    row = next((r for r in table.rows if item.row is None or (r and re.search(item.row, r[0], re.IGNORECASE))), None)
    text = row[item.column] if row is not None and item.column < len(row) else None
    _text_values(ctx, item, section, "note", note.doc_id, _table_locator(table, row[0] if row else None), text)


def _named_rows(ctx: _Ctx, item: NamedRows, section: _Section) -> None:
    note = ctx.refs.note
    assert note is not None
    table = _table(ctx, item)
    if table is None:
        ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, "-", "the table was not found"))
        return
    header = table.rows[0]
    for column in item.columns:
        col = _column(header, column.header)
        if col is None:
            ctx.out.append(_template_changed(f"{item.id}.{column.header}", item.label, "note", note.doc_id,
                                             _table_locator(table), f"no column matches /{column.header}/"))
            continue
        family = column.ours[len("fact:"):] if column.ours.startswith("fact:") else column.ours
        rows_ours = ctx.facts.by_row(family)
        group = f"{item.id}.{_slug(header[col])}"
        made: list[tuple[int, Comparison]] = []
        for index, row in enumerate(table.rows[1:], start=1):
            if not row or col >= len(row) or not row[0].strip():
                continue
            name = row[0]
            key: str | None
            if ctx.company and same_name(name, ctx.company):
                key = item.issuer_row
            else:
                key = next((k for k in rows_ours if same_name(name, k)), None)
            label = f"{item.label}: {header[col]}, {name}"
            number, token, na = first_number(row[col])
            value = None if number is None else number * column.scale.factor
            row_target = column if key is None else column.model_copy(
                update={"also": tuple(_qualified(a, f"#{key}") for a in column.also)})
            probe = _Probe(f"{item.id}.{_slug(name)}.{_slug(header[col])}", label, "note", note.doc_id,
                           _table_locator(table, name, header[col]), token or row[col], value, row_target, section,
                           not_applicable=na, group=group)
            if key is None:
                made.append((index, _make(probe, Ours(family, None, None, name, why="is not in the RHP's table"),
                                          DiffKind.NOT_COMPARED,
                                          f"Not compared: the RHP's peer table has no row for '{name}'.")))
                continue
            ours = ctx.resolve(f"fact:{family}#{key}")
            if key == item.issuer_row and column.issuer and ours.value is None:
                # An unlisted issuer has no market figure in the RHP's table: compare with our own calculation.
                ours = ctx.resolve(column.issuer)
                probe.target = column.model_copy(update={"also": (), "ours": column.issuer})
            made.append((index, compare_number(ctx, probe, ours)))
        made = _copied_column(table, col, made)
        ctx.out.extend(c for _, c in made)


def _qualified(spec: str, suffix: str) -> str:
    """A table field named in `also` takes the row (#name) or period (@label) of the value being compared."""
    body = spec.split(":", 1)[1] if re.match(r"^(metric|fact|bank|policy):", spec) else spec
    return spec if "#" in body or "@" in body else spec + suffix


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "x"


def _copied_column(table, col: int, made: list[tuple[int, Comparison]]) -> list[tuple[int, Comparison]]:  # type: ignore[no-untyped-def]
    """When every differing value of a column equals, row by row, another column of the same table, it was copied."""
    differing = [(i, c) for i, c in made if c.kind in (DiffKind.TRANSCRIPTION, DiffKind.LINK_ERROR)]
    if len(differing) < 2:
        return made
    header = table.rows[0]
    for other in range(1, len(header)):
        if other == col:
            continue
        equal = True
        for index, _ in differing:
            row = table.rows[index]
            mine, _, _ = first_number(row[col] if col < len(row) else None)
            theirs, _, _ = first_number(row[other] if other < len(row) else None)
            if mine is None or theirs is None or mine != theirs:
                equal = False
                break
        if equal:
            source = header[other]
            updated = []
            for index, c in made:
                if (index, c) in differing:
                    rhp = "prints 'NA'" if c.ours_value is None else f"gives {c.ours}"
                    text = (f"The note's {header[col]} equals its {source} in this row and in every other row that "
                            f"differs from the RHP: the column appears to have been copied from {source}. "
                            f"The RHP {rhp} for this company.")
                    c = c.model_copy(update={"kind": DiffKind.COPIED, "explanation": text,
                                             "severity": DEFAULT_SEVERITY[DiffKind.COPIED]})
                updated.append((index, c))
            return updated
    return made


_MONTHS = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)"


def period_end(header: str) -> date | None:
    """'June 30, 2026' -> 2026-06-30; '2026', 'FY2026', 'FY 26', 'March 31, 2026' -> 2026-03-31."""
    text = header.strip()
    if re.search(_MONTHS, text, re.IGNORECASE):
        found = re.search(rf"({_MONTHS}\.?\s+\d{{1,2}},?\s*\d{{4}}|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS}\.?,?\s*\d{{4}})",
                          text, re.IGNORECASE)
        if found:
            return parse_date(re.sub(r"(\d)(st|nd|rd|th)", r"\1", found.group(1)))
    match = re.fullmatch(r"(?:FY\s*)?(\d{4}|\d{2})(?:\s*-\s*\d{2,4})?", text, re.IGNORECASE)
    if match:
        year = int(match.group(1))
        year = year + 2000 if year < 100 else year
        return date(year, 3, 31)
    return None


def _period_key(ctx: _Ctx, family: str, end: date) -> str | None:
    """The key of a periodic fact or metric whose period ends on `end`; full years before stubs."""
    is_fact = family.startswith("fact:")
    base = family[len("fact:"):] if is_fact else family
    if is_fact:
        labels = list(ctx.facts.by_period(base))
    else:
        labels = [mid.partition("@")[2] for mid in ctx.calc.metrics if mid.partition("@")[0] == base and "#" not in mid]
    found = [(p, lbl) for lbl in labels if (p := _period_of(lbl)) is not None and p.end == end]
    if not found:
        return None
    found.sort(key=lambda x: (not x[0].fiscal_year, x[1]))
    return f"{family}@{found[0][1]}"


def _period_rows(ctx: _Ctx, item: PeriodRows, section: _Section) -> None:
    note = ctx.refs.note
    assert note is not None
    table = _table(ctx, item)
    if table is None:
        ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, "-", "the table was not found"))
        return
    header = table.rows[0]
    ends = [period_end(h) for h in header]
    periods = [(i, e) for i, e in enumerate(ends) if e is not None and i > 0]
    for line in item.lines:
        row = next((r for r in table.rows[1:] if r and re.search(line.row, r[0], re.IGNORECASE)), None)
        group = f"{item.id}.{_slug(line.row)}"
        if row is None:
            ctx.out.append(_template_changed(group, item.label, "note", note.doc_id, _table_locator(table),
                                             f"no row matches /{line.row}/"))
            continue
        values = [c for c in row[1:] if c.strip()]
        if len(values) < len(periods):
            ctx.out.append(Comparison(
                item_id=f"{group}.alignment", label=f"{item.label}: {row[0]}", source="note", doc_id=note.doc_id,
                locator=_table_locator(table, row[0]), reference=" | ".join(row[1:]), kind=DiffKind.TRANSCRIPTION,
                severity=_severity(line, DiffKind.TRANSCRIPTION),
                explanation=f"The row has {len(values)} values for {len(periods)} periods: the values cannot be read "
                            "against the column headings.", group=group))
            continue
        for col, end in periods:
            if col >= len(row):
                continue
            key = _period_key(ctx, line.ours, end)
            number, token, na = first_number(row[col])
            value = None if number is None else number * line.scale.factor
            period_label = key.partition("@")[2] if key else ""
            line_target = line if key is None else line.model_copy(
                update={"also": tuple(_qualified(a, f"@{period_label}") for a in line.also)})
            probe = _Probe(f"{group}.{end.isoformat()}", f"{item.label}: {row[0]}, {header[col]}", "note",
                           note.doc_id, _table_locator(table, row[0], header[col]), token or row[col], value,
                           line_target, section, not_applicable=na, group=group)
            if key is None:
                ctx.out.append(_make(probe, Ours(line.ours, None, None, row[0].lower(),
                                                 why=f"has no value for the period ending {end.isoformat()}"),
                                     DiffKind.NOT_COMPARED,
                                     f"Not compared: we have no {row[0].lower()} for the period ending "
                                     f"{end.isoformat()}."))
                continue
            ctx.out.append(compare_number(ctx, probe, ctx.resolve(key)))


_ROLE_WORDS = {
    "nominee": r"\bnominee\b",
    "independent": r"(?<!non-)(?<!non )\bindependent\b",
    "executive": r"whole[\s-]*time|\bexecutive\s+director|managing\s+director|\bwtd\b|\bmd\b|\bexecutive\b",
    "non_executive": r"non[\s-]*executive",
}


def _role(text: str) -> str | None:
    lowered = text.lower()
    if re.search(_ROLE_WORDS["nominee"], lowered):
        return "nominee"
    if re.search(_ROLE_WORDS["non_executive"], lowered) and not re.search(_ROLE_WORDS["independent"], lowered):
        return "non_executive"
    if re.search(_ROLE_WORDS["independent"], lowered):
        return "independent"
    if re.search(_ROLE_WORDS["executive"], lowered):
        return "executive"
    return None


_ROLE_NAME = {"nominee": "a nominee director", "independent": "an independent director",
              "executive": "an executive (whole-time) director", "non_executive": "a non-executive director"}


def _directors(ctx: _Ctx, item: Directors, section: _Section) -> None:
    note = ctx.refs.note
    assert note is not None
    table = _table(ctx, item)
    if table is None:
        ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, "-", "the table was not found"))
        return
    header = table.rows[0]
    name_col, role_col = _column(header, item.name), _column(header, item.designation)
    if name_col is None or role_col is None:
        ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, _table_locator(table),
                                         "the name or designation column was not found"))
        return
    board = {name: fact for name, fact in ctx.facts.by_row(item.ours).items() if fact.usable}
    if not board:
        ctx.out.append(_template_changed(item.id, item.label, "note", note.doc_id, _table_locator(table),
                                         "the RHP's list of directors was not read"))
        return
    seen: set[str] = set()
    rows: list[tuple[str, str, str | None, Fact | None]] = []
    for row in table.rows[1:]:
        if len(row) <= max(name_col, role_col) or not row[name_col].strip():
            continue
        name, role = row[name_col], row[role_col]
        key = next((k for k in board if same_name(name, k)), None)
        if key is not None:
            seen.add(key)
        rows.append((name, role, key, board.get(key) if key else None))
    findings: dict[str, tuple[str, str, str]] = {}
    for name, role, key, fact in rows:
        ours_text = str(fact.value) if fact is not None else None
        target = Target(ours=f"fact:{item.ours}#{key or name}")
        probe = _Probe(f"{item.id}.{_slug(name)}", f"{item.label}: {name}", "note", note.doc_id,
                       _table_locator(table, name, header[role_col]), role, None, target, section, group=item.id)
        ours = Ours(f"fact:{item.ours}#{key}" if key else item.ours, None, None, "designation", text=ours_text,
                    evidence=_cite(fact))
        if fact is None:
            ctx.out.append(_make(probe, ours, DiffKind.TRANSCRIPTION,
                                 f"The RHP's list of directors has no one named '{name}'.").model_copy(
                update={"ours": "not in the RHP"}))
            continue
        mine, theirs = _role(role), _role(ours_text or "")
        chair_note = "chair" in (ours_text or "").lower() and "chair" not in role.lower()
        base = {"ours": ours_text or ""}
        if _norm_name(role) == _norm_name(ours_text or ""):
            ctx.out.append(_make(probe, ours, DiffKind.AGREES, "Agrees with the RHP.").model_copy(update=base))
            continue
        where = ", ".join(ours.evidence) or "the RHP"
        if mine != theirs and theirs is not None:
            consequence = ""
            if mine == "independent" and theirs in ("nominee", "executive"):
                consequence = f" {_ROLE_NAME[theirs].capitalize()} is not independent."
            elif theirs == "independent" and mine in ("executive", "nominee"):
                consequence = f" The note presents an independent director as {_ROLE_NAME[mine]}."
            text = f"The note calls {name} '{role}'; the RHP ({where}) says '{ours_text}'.{consequence}"
            findings[name] = (mine or "", theirs, text)
            ctx.out.append(_make(probe, ours, DiffKind.DESIGNATION, text).model_copy(update=base))
        elif chair_note:
            ctx.out.append(_make(probe, ours, DiffKind.DESIGNATION,
                                 f"The note calls {name} '{role}'; the RHP ({where}) says '{ours_text}': the note "
                                 "omits that this director chairs the board.", severity="minor").model_copy(update=base))
        else:
            ctx.out.append(_make(probe, ours, DiffKind.DESIGNATION,
                                 f"Same role in other words: the note says '{role}', the RHP ({where}) says "
                                 f"'{ours_text}'. Use the RHP's wording.", severity="info").model_copy(update=base))
    # Two directors whose roles were exchanged: each one's note role is the other's RHP role.
    names = list(findings)
    swapped: dict[str, str] = {}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            (note_a, rhp_a, _), (note_b, rhp_b, _) = findings[a], findings[b]
            if note_a and note_b and note_a == rhp_b and note_b == rhp_a and a not in swapped and b not in swapped:
                swapped[a], swapped[b] = b, a
    for idx, c in enumerate(ctx.out):
        if c.group != item.id or c.kind is not DiffKind.DESIGNATION:
            continue
        person = next((n for n in swapped if c.label.endswith(f": {n}")), None)
        if person is not None:
            pair = sorted((person, swapped[person]))
            ctx.out[idx] = c.model_copy(update={
                "explanation": c.explanation + f" The designations of {pair[0]} and {pair[1]} appear to be swapped."})
    missing = [k for k in board if k not in seen]
    if missing and rows:
        listed = "; ".join(f"{k} ({board[k].value})" for k in missing)
        ctx.out.append(Comparison(
            item_id=f"{item.id}.omitted", label=item.label, source="note",
            doc_id=note.doc_id, locator=_table_locator(table), reference=f"{len(rows)} directors listed",
            ours=f"{len(board)} directors in the RHP", kind=DiffKind.OMITTED, severity="minor",
            explanation=f"The note lists {len(rows)} of the RHP's {len(board)} directors; it omits {listed}.",
            evidence=_cite(board[missing[0]]), group=f"{item.id}.omitted"))


# ------------------------------------------------------------------------------------------ the deck


def _deck_ratio(ctx: _Ctx, item: DeckRatio, section: _Section) -> None:
    deck = ctx.refs.deck
    assert deck is not None
    text = deck.text
    pct_match = re.search(item.percent, text, re.IGNORECASE | re.MULTILINE)
    amount_match = re.search(item.amount, text, re.IGNORECASE | re.MULTILINE)
    if pct_match is None or amount_match is None:
        ctx.out.append(_template_changed(item.id, item.label, "deck", deck.doc_id, "deck text",
                                         "the percentage or the amount was not found"))
        return
    stated, pct_token, _ = first_number(pct_match.group("pct"))
    amount, amount_token, _ = first_number(amount_match.group("amount"))
    if stated is None or amount is None:
        ctx.out.append(_template_changed(item.id, item.label, "deck", deck.doc_id, "deck text",
                                         "the percentage or the amount could not be read"))
        return
    rupees = amount * item.scale.factor
    denominator = ctx.resolve(item.denominator)
    target = Target(ours=item.denominator, tolerance=item.tolerance)
    probe = _Probe(item.id, item.label, "deck", deck.doc_id, "exposure deck", f"{pct_token}%", stated, target,
                   section)
    if denominator.value is None:
        ctx.out.append(_make(probe, denominator, DiffKind.NOT_COMPARED,
                             f"Not compared: the {denominator.name} is not available."))
        return
    with localcontext(CTX):
        computed = rupees / denominator.value * 100
    ours = Ours(f"{item.denominator} (recomputed)", computed, "percent",
                f"exposure as a share of the {denominator.name.removeprefix('bank ')}", evidence=denominator.evidence)
    amount_text = f"{format_indian(amount, 2)}{item.scale.suffix}"
    if _within(stated, computed, item.tolerance):
        ctx.out.append(_make(probe, ours, DiffKind.AGREES,
                             f"Agrees: {amount_text} ÷ {show(denominator.value, 'rupee', Scale.CRORE)} = "
                             f"{format_indian(computed, 2)}%."))
    else:
        tried = []
        hit = None
        for spec in item.also:
            other = ctx.resolve(spec)
            if other.value is None:
                continue
            with localcontext(CTX):
                pct = rupees / other.value * 100
            tried.append(f"{other.name.removeprefix('bank ')} {format_indian(pct, 2)}%")
            if _within(stated, pct, item.tolerance):
                hit = other
        if hit is not None:
            ctx.out.append(_make(probe, ours, DiffKind.BASIS,
                                 f"The deck's {pct_token}% divides {amount_text} by the {hit.name.removeprefix('bank ')}"
                                 f", not the {denominator.name.removeprefix('bank ')}, which gives "
                                 f"{format_indian(computed, 2)}%.", matched=hit.ref))
        else:
            ctx.out.append(_make(probe, ours, DiffKind.INTERNAL,
                                 f"The deck states {pct_token}%, but its own exposure ({amount_text}) ÷ the "
                                 f"{denominator.name.removeprefix('bank ')} "
                                 f"({show(denominator.value, 'rupee', Scale.CRORE)}) = {format_indian(computed, 2)}%. "
                                 + (f"No other capital measure gives {pct_token}% either: {'; '.join(tried)}."
                                    if tried else "")))
    if item.compare_amount:
        held = ctx.resolve(item.compare_amount)
        amount_probe = _Probe(f"{item.id}.amount", f"{item.label}: amount", "deck", deck.doc_id, "exposure deck",
                              amount_token, rupees, Target(ours=item.compare_amount, scale=item.scale), section)
        ctx.out.append(compare_number(ctx, amount_probe, held))
    stated_date = parse_date(amount_match.group("date")) if "date" in amount_match.groupdict() and \
        amount_match.group("date") else None
    if stated_date is not None:
        as_of = ctx.bank.exposure.as_of
        date_probe = _Probe(f"{item.id}.as_of", f"{item.label}: date", "deck", deck.doc_id, "exposure deck",
                            stated_date.isoformat(), None, Target(ours="bank:exposure.as_of"), section)
        held_date = Ours("bank:exposure.as_of", None, "date", "exposure date in the bank parameters",
                         evidence=(f"bank parameters as of {ctx.bank.as_of.isoformat()}",))
        if stated_date == as_of:
            ctx.out.append(_make(date_probe, held_date, DiffKind.AGREES, "Same date as the bank parameters.").model_copy(
                update={"ours": as_of.isoformat()}))
        else:
            ctx.out.append(_make(date_probe, held_date, DiffKind.AS_OF,
                                 f"The deck's exposure is as on {stated_date.isoformat()}; the bank parameters used "
                                 f"for the limits are as of {as_of.isoformat()}.").model_copy(
                update={"ours": as_of.isoformat()}))


# ------------------------------------------------------------------------------------------ across documents


# The agency's key financial indicators against the RHP and the product's own ratios: (rating field, ours, the
# agency's name, our name, unit, scale shown in). Agencies adjust debt, income and interest their own way, so a
# difference is information for the reviewer, never an error in either document.
_CROSS = (
    ("rating.kfi.operating_income", "fact:rhp.revenue", "operating income", "revenue from operations", "rupee",
     Scale.CRORE),
    ("rating.kfi.pat", "fact:rhp.pat", "profit after tax", "restated profit after tax", "rupee", Scale.CRORE),
    ("rating.kfi.ebitda", "fact:rhp.ebitda", "PBILDT (EBITDA)", "EBITDA", "rupee", Scale.CRORE),
    ("rating.kfi.pat_margin", "fin.pat_margin", "PAT margin", "PAT margin (PAT ÷ revenue from operations)", "percent",
     Scale.UNIT),
    ("rating.kfi.gearing", "fin.debt_to_equity", "debt to net worth", "debt to equity (borrowings ÷ net worth)",
     "times", Scale.UNIT),
    ("rating.kfi.interest_coverage", "fin.interest_coverage", "interest coverage",
     "interest coverage (EBITDA ÷ finance costs)", "times", Scale.UNIT),
)


def _cross_documents(ctx: _Ctx) -> None:
    """The rating rationale's key financials against the RHP's restated figures and our ratios, year by year."""
    for rating_field, ours_family, rating_name, our_name, unit, scale in _CROSS:
        # amounts print to 0.01 crore and ratios to 0.01: within that they agree; within 0.5% the gap is immaterial
        section = _Section(tolerance=Decimal("0.005"), immaterial=Decimal("0.5"))
        for label, fact in sorted(ctx.facts.by_period(rating_field).items()):
            period = _period_of(label)
            if period is None or not fact.usable or not isinstance(fact.value, Decimal):
                continue
            key = _period_key(ctx, ours_family, period.end)
            if key is None:
                continue
            ours = ctx.resolve(key)
            if ours.value is None:
                continue
            rating_value = fact.value
            target = Target(ours=key, scale=scale)
            probe = _Probe(f"cross.{rating_field.split('.')[-1]}.{label}", f"Rating rationale {rating_name}, {label}",
                           "documents", fact.chosen.doc_id if fact.chosen else None,
                           ", ".join(_cite(fact)) or "rating rationale", show(rating_value, unit, scale),
                           rating_value, target, section, group="cross.rating_vs_rhp")
            diff = rating_value - ours.value
            if abs(diff) <= section.tolerance * scale.factor:
                ctx.out.append(_make(probe, ours, DiffKind.AGREES, "The rating rationale agrees with the RHP."))
                continue
            share = abs(diff) / abs(ours.value) * 100 if ours.value else None
            kind = DiffKind.IMMATERIAL if share is not None and share <= section.immaterial else DiffKind.CROSS_DOCUMENT
            source = "the RHP's" if ours_family.startswith("fact:") else "our"
            note = (fact.chosen.record.note or "") if fact.chosen else ""
            adjusted = " (the agency's own adjusted basis)" if "adjust" in note.lower() else ""
            ctx.out.append(_make(probe, ours, kind,
                                 f"The rating rationale reports {rating_name} of {show(rating_value, unit, scale)}"
                                 f"{adjusted} for {label}; {source} {our_name} is {show(ours.value, unit, scale)} "
                                 f"(difference {show(abs(diff), unit, scale)}"
                                 + (f", {format_indian(share, 2 if share < 1 else 1)}%" if share is not None else "")
                                 + "). The RHP's restated figures govern; the agency reports on its own basis."))


# ------------------------------------------------------------------------------------------ source search


def renderings(value: Decimal, scale: Scale, unit: str | None) -> list[str]:
    """How a value could be printed in a filing: in crore, million and lakh when it is an amount."""
    out: list[str] = []
    if unit == "rupee":
        amounts = [value / Scale.CRORE.factor, value / Scale.MILLION.factor, value / Scale.LAKH.factor]
    else:
        amounts = [value / scale.factor if scale is not Scale.FRACTION else value]
    for amount in amounts:
        whole = amount == amount.to_integral_value()
        for places in (2, 1, 0) if whole else (2, 1):
            plain = f"{abs(amount):.{places}f}"
            out += [plain, format_indian(abs(amount), places)]
            integer, _, fraction = plain.partition(".")
            western = f"{int(integer):,}" + (f".{fraction}" if fraction else "")
            out.append(western)
    return list(dict.fromkeys(o for o in out if o not in ("0.0", "0.00")))


def find_in_sources(sources: Sequence[SourcePages], value: Decimal, scale: Scale, unit: str | None) -> tuple[str, int] | None:
    patterns = [re.compile(rf"(?<![\d.,]){re.escape(r)}(?![\d])") for r in renderings(value, scale, unit)]
    for source in sources:
        for number, page in enumerate(source.pages, start=1):
            if any(p.search(page) for p in patterns):
                return source.doc_id, number
    return None


# ------------------------------------------------------------------------------------------ the run


def reconcile(refmap: ReferenceMap, refs: ReferenceSet, *, facts: FactSet, calc: CalcResult, bank: BankParams,
              policy: PolicyConfig, board: str, lot: Decimal | None = None, map_sha256: str | None = None,
              ) -> ReconciliationReport:
    """Compare every mapped reference value with ours and explain each difference."""
    from ipo_note.reconcile.integrity import scan_workbook

    company = facts.text("rhp.company_name")
    ctx = _Ctx(facts, calc, bank, policy, board, refs, lot, company)
    if refmap.working is not None and refs.working is not None:
        wb = refs.working
        missing = [s for s in refmap.working.sheets if wb.sheet_name(s) is None]
        for sheet in missing:
            ctx.out.append(_template_changed(f"working.sheet.{_slug(sheet)}", f"Sheet '{sheet}'", "working", wb.doc_id,
                                             sheet, f"the working has no sheet named '{sheet}'"))
        cells = [i for i in refmap.working.items if isinstance(i, CellItem)]
        for cell_item in cells:
            try:
                at = wb.resolve(CellRef.parse(cell_item.at))
            except ValueError:
                at = None
            if at is not None:
                ctx.cell_items[at] = cell_item
        _first_pass_kinds(ctx, cells, refmap.working)
        _working_cells(ctx, cells, refmap.working)
        _policy_quotes(ctx, [i for i in refmap.working.items if isinstance(i, PolicyQuote)], refmap.working)
        for working_item in refmap.working.items:
            if isinstance(working_item, TextItem):
                _working_text(ctx, working_item, refmap.working)
        if refmap.working.integrity:
            ctx.out.extend(scan_workbook(wb, bank=bank, calc=calc))
    if refmap.note is not None and refs.note is not None:
        for note_item in refmap.note.items:
            if isinstance(note_item, TableCell):
                _note_cells(ctx, [note_item], refmap.note)
            elif isinstance(note_item, TextItem):
                _note_text(ctx, note_item, refmap.note)
            elif isinstance(note_item, NamedRows):
                _named_rows(ctx, note_item, refmap.note)
            elif isinstance(note_item, PeriodRows):
                _period_rows(ctx, note_item, refmap.note)
            elif isinstance(note_item, Directors):
                _directors(ctx, note_item, refmap.note)
    if refmap.deck is not None and refs.deck is not None:
        for deck_item in refmap.deck.items:
            if isinstance(deck_item, DeckRatio):
                _deck_ratio(ctx, deck_item, refmap.deck)
            elif isinstance(deck_item, TextItem):
                _text_values(ctx, deck_item, refmap.deck, "deck", refs.deck.doc_id, "exposure deck", refs.deck.text)
    if refmap.cross_documents:
        _cross_documents(ctx)
    _consistency(ctx)
    comparisons = tuple(ctx.out)
    ids = [c.item_id for c in comparisons]
    if len(set(ids)) != len(ids):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        raise ValueError(f"two comparisons share an id: {', '.join(dupes[:5])}")
    payload = json.dumps([refmap.template, map_sha256, [c.model_dump(mode="json") for c in comparisons]],
                         sort_keys=True, ensure_ascii=False, default=str)
    return ReconciliationReport(template=refmap.template, map_sha256=map_sha256, documents=refs.doc_ids,
                                comparisons=comparisons, fingerprint=hashlib.sha256(payload.encode()).hexdigest())


def _consistency(ctx: _Ctx) -> None:
    """One quantity that a reference states more than once, with different values (the note's P/E in its summary
    and in its rationale): whichever is right, the document contradicts itself."""
    groups: dict[tuple[str, str], list[Comparison]] = {}
    for c in ctx.out:
        if c.reference_value is not None and c.ours_ref and c.source in ("note", "deck") \
                and not c.item_id.startswith(("integrity.", "consistency.")):
            groups.setdefault((c.source, c.ours_ref), []).append(c)
    for (source, ours_ref), members in groups.items():
        values = [m.reference_value for m in members if m.reference_value is not None]
        top = max(abs(v) for v in values) if values else ZERO
        if len(members) < 2 or top == 0 or max(values) - min(values) <= top * Decimal("0.0001"):
            continue
        by_value: dict[str, list[str]] = {}
        for m in members:
            by_value.setdefault(m.reference, []).append(m.label)
        stated = "; ".join(f"{value} ({', '.join(labels)})" for value, labels in by_value.items())
        first = members[0]
        ctx.out.append(Comparison(
            item_id=f"consistency.{source}.{_slug(ours_ref)}", label=_cap(ctx.resolve(ours_ref).name),
            source=source, doc_id=first.doc_id, locator=", ".join(dict.fromkeys(m.locator for m in members))[:300],
            reference=" / ".join(by_value), ours_ref=ours_ref, ours_value=first.ours_value, ours=first.ours,
            kind=DiffKind.INTERNAL, severity="minor",
            explanation=f"The {SOURCE_LABEL[source]} states this figure {len(by_value)} ways: {stated}. Our figure is "
                        f"{first.ours}.", group=f"consistency.{source}.{_slug(ours_ref)}"))


def _first_pass_kinds(ctx: _Ctx, cells: Sequence[CellItem], section: _Section) -> None:
    """Classify every mapped cell once, so a consequence can tell a link error among its causes."""
    wb = ctx.refs.working
    assert wb is not None
    saved = list(ctx.out)
    ctx.out = []
    _working_cells_plain(ctx, cells, section)
    for c in ctx.out:
        at = next((a for a, i in ctx.cell_items.items() if i.id == c.item_id), None)
        if at is not None:
            ctx.kinds[at] = c.kind
    ctx.out = saved


def _working_cells_plain(ctx: _Ctx, items: Sequence[CellItem], section: _Section) -> None:
    wb = ctx.refs.working
    assert wb is not None
    for item in items:
        at, _ = _cell_probe(ctx, item, section)
        if at is None:
            continue
        raw = wb.value(at)
        if not isinstance(raw, Decimal) or isinstance(raw, bool):
            continue
        probe = _Probe(item.id, item.label, "working", wb.doc_id, str(at), f"{raw.normalize():f}",
                       raw * item.scale.factor, item, section, cell=at)
        ctx.out.append(compare_number(ctx, probe, ctx.resolve(item.ours)))


__all__ = ["Comparison", "DiffKind", "ReconciliationReport", "find_in_sources", "first_number", "period_end",
           "reconcile", "renderings", "same_name", "show"]
