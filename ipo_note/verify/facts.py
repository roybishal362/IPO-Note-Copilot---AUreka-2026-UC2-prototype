"""Cross-document assembly of facts (Data Document section 5: source hierarchy and conflict rules).

Each extractor reports what one document says. This module lines the documents up field by field:

- The source hierarchy proposes a value: 1 offer document, 2 official exchange, issuer or lead-manager filing,
  3 anchor allocation filing (the primary source for anchor data), 5 approved public snapshot, 6 previous notes
  and workings (format and logic reference only).
- Within one rank, a later-dated filing supersedes an earlier one (an amended price band, for example).
- When documents disagree, the fact is marked CONFLICT with every candidate listed. The proposal is used for
  calculations, which are then marked provisional; the reviewer decides at gate G1. Nothing is chosen silently.
  A selection made at G1 (fact key -> the chosen candidate's reference) turns the conflict into RESOLVED, keeping
  every candidate for the record.
- A placeholder ([●]) or a stated "NA" is never treated as a value, and never as zero.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from ipo_note.calc.core import Q
from ipo_note.records import DocType, ExtractedFieldRecord, FieldStatus, FieldValue

RANK: dict[DocType, int] = {
    DocType.RHP: 1,
    DocType.PROSPECTUS: 1,
    DocType.NSE_ISSUE_INFO: 2,
    DocType.POST_ANCHOR_PARAMS: 2,
    DocType.PRICE_BAND_AD: 2,
    DocType.ANCHOR_LETTER: 3,
    DocType.RATING_RATIONALE: 5,
    DocType.MARKET_LINKS: 5,
    DocType.REFERENCE_WORKING: 6,
    DocType.REFERENCE_NOTE: 6,
    DocType.DRHP: 7,  # superseded by the RHP; used only when nothing better exists
}
DEFAULT_RANK = 8

# The same fact under different field ids in different documents. The first id names the fact.
CONCEPTS: dict[str, tuple[str, ...]] = {
    "rhp.fresh_issue_shares": ("rhp.fresh_issue_shares", "issue.fresh_issue_shares"),
    "rhp.ofs_shares": ("rhp.ofs_shares", "issue.ofs_shares"),
    "rhp.employee_reservation_shares": (
        "rhp.employee_reservation_shares",
        "issue.employee_reservation_shares",
        "category.employee_shares",
    ),
    "rhp.face_value": ("rhp.face_value", "issue.face_value"),
    "anchor.total_shares": ("anchor.total_shares", "category.anchor_shares"),
}
# Facts whose primary source is not the offer document (Data Document 5: the anchor filing for anchor data).
PRIMARY_SOURCE: dict[str, DocType] = {
    "anchor.total_shares": DocType.ANCHOR_LETTER,
    "anchor.price": DocType.ANCHOR_LETTER,
}
_CONCEPT_OF = {field_id: concept for concept, ids in CONCEPTS.items() for field_id in ids}


def concept_of(field_id: str) -> str:
    """The id a fact is kept under: documents that name one fact differently share one key."""
    return _CONCEPT_OF.get(field_id, field_id)


class FactStatus(str, Enum):
    SINGLE = "single"  # one source
    AGREED = "agreed"  # several sources, same value
    SUPERSEDED = "superseded"  # a later filing of the same rank replaced an earlier value
    CONFLICT = "conflict"  # sources disagree: the reviewer decides
    RESOLVED = "resolved"  # sources disagreed and a reviewer selected one (gate G1)
    PLACEHOLDER = "placeholder"  # only placeholders ([●]) found
    NOT_APPLICABLE = "not_applicable"  # the source prints NA or a dash
    MISSING = "missing"


@dataclass(frozen=True)
class DocumentFields:
    """One document's extraction results, as the resolver needs them."""

    doc_id: str
    doc_type: DocType
    records: Mapping[str, ExtractedFieldRecord]
    dated: date | None = None


@dataclass(frozen=True)
class Candidate:
    doc_id: str
    doc_type: DocType
    rank: int
    dated: date | None
    key: str
    record: ExtractedFieldRecord

    @property
    def ref(self) -> str:
        return f"{self.doc_id}:{self.key}"

    @property
    def usable(self) -> bool:
        return self.record.value is not None and not self.record.placeholder_flag


@dataclass(frozen=True)
class Fact:
    key: str
    status: FactStatus
    chosen: Candidate | None
    candidates: tuple[Candidate, ...]
    disagreeing: tuple[Candidate, ...] = ()
    note: str | None = None

    @property
    def value(self) -> FieldValue:
        return self.chosen.record.value if self.chosen is not None else None

    @property
    def unit(self) -> str | None:
        return self.chosen.record.unit if self.chosen is not None else None

    @property
    def usable(self) -> bool:
        return self.chosen is not None and self.status not in (FactStatus.PLACEHOLDER, FactStatus.NOT_APPLICABLE,
                                                                FactStatus.MISSING)


def _split_key(key: str, field_id: str) -> str:
    """The period/row suffix of a record key ('@FY2026', '#Name'), after its field id."""
    return key[len(field_id):] if key.startswith(field_id) else ""


def _same(a: FieldValue, b: FieldValue) -> bool:
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return a == b
    if isinstance(a, str) and isinstance(b, str):
        squash = lambda s: re.sub(r"[^0-9a-z]+", " ", s.casefold()).strip()  # noqa: E731
        return squash(a) == squash(b)
    return a == b


def _order(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Best first: lowest rank, then the latest-dated filing, then document order."""
    indexed = list(enumerate(candidates))
    indexed.sort(key=lambda pair: (pair[1].rank, -(pair[1].dated.toordinal() if pair[1].dated else 0), pair[0]))
    return [c for _, c in indexed]


def _resolve(key: str, candidates: list[Candidate]) -> Fact:
    usable = _order(c for c in candidates if c.usable)
    if not usable:
        if any(c.record.status is FieldStatus.NOT_APPLICABLE for c in candidates):
            stated = next(c for c in candidates if c.record.status is FieldStatus.NOT_APPLICABLE)
            return Fact(key, FactStatus.NOT_APPLICABLE, stated, tuple(candidates), note=stated.record.note)
        if any(c.record.placeholder_flag for c in candidates):
            holder = next(c for c in candidates if c.record.placeholder_flag)
            return Fact(key, FactStatus.PLACEHOLDER, holder, tuple(candidates), note="printed as a placeholder ([●])")
        reason = next((c.record.note for c in candidates if c.record.note), None)
        return Fact(key, FactStatus.MISSING, None, tuple(candidates), note=reason or "no source states it")
    chosen = usable[0]
    differing = [c for c in usable[1:] if not _same(c.record.value, chosen.record.value)]
    if not differing:
        status = FactStatus.AGREED if len(usable) > 1 else FactStatus.SINGLE
        return Fact(key, status, chosen, tuple(candidates))
    # Text differences are wording, not numbers: listed for the reviewer, not raised as conflicts.
    if all(isinstance(c.record.value, str) for c in differing):
        return Fact(key, FactStatus.AGREED if len(usable) > 1 else FactStatus.SINGLE, chosen, tuple(candidates),
                    tuple(differing), note="sources word it differently")
    superseded = all(c.rank == chosen.rank and c.dated and chosen.dated and c.dated < chosen.dated for c in differing)
    if superseded:
        older = ", ".join(f"{c.ref} ({c.dated.isoformat()})" for c in differing if c.dated)
        return Fact(key, FactStatus.SUPERSEDED, chosen, tuple(candidates), tuple(differing),
                    note=f"later filing ({chosen.dated.isoformat() if chosen.dated else '-'}) supersedes {older}")
    return Fact(key, FactStatus.CONFLICT, chosen, tuple(candidates), tuple(differing),
                note="sources disagree; proposed by the source hierarchy, decided by the reviewer")


class FactSet:
    """All facts of one run, keyed like extraction records ('rhp.pat@FY2026', 'rhp.peers.pe#Name')."""

    def __init__(self, documents: Iterable[DocumentFields], selections: Mapping[str, str] | None = None):
        selections = dict(selections or {})
        grouped: dict[str, list[Candidate]] = {}
        for doc in documents:
            base_rank = RANK.get(doc.doc_type, DEFAULT_RANK)
            for key, record in doc.records.items():
                concept = _CONCEPT_OF.get(record.field_id, record.field_id)
                fact_key = concept + _split_key(key, record.field_id)
                rank = 0 if PRIMARY_SOURCE.get(concept) is doc.doc_type else base_rank
                grouped.setdefault(fact_key, []).append(Candidate(doc.doc_id, doc.doc_type, rank, doc.dated, key, record))
        self.facts: dict[str, Fact] = {key: _resolve(key, cands) for key, cands in grouped.items()}
        for key, ref in selections.items():
            fact = self.facts.get(key)
            if fact is None or fact.status is not FactStatus.CONFLICT:
                raise ValueError(f"{key}: a source was selected, but this fact has no conflict to resolve")
            picked = next((c for c in fact.candidates if c.usable and c.ref == ref), None)
            if picked is None:
                raise ValueError(f"{key}: {ref!r} is not one of its sources")
            others = tuple(c for c in fact.candidates if c.usable and c is not picked
                           and not _same(c.record.value, picked.record.value))
            self.facts[key] = Fact(key, FactStatus.RESOLVED, picked, fact.candidates, others,
                                   note=f"the reviewer selected {ref} over {', '.join(c.ref for c in others)}")

    def get(self, key: str) -> Fact | None:
        return self.facts.get(key)

    @property
    def conflicts(self) -> list[Fact]:
        return [f for f in self.facts.values() if f.status is FactStatus.CONFLICT]

    def q(self, key: str, name: str, unit: str | None = None) -> Q:
        """A fact as a calculation input. Placeholders, stated NA and missing facts are unusable, never zero."""
        fact = self.facts.get(key)
        if fact is None:
            return Q(None, key, name, unit, note="not found in any document")
        if not fact.usable:
            label = {
                FactStatus.PLACEHOLDER: "is a placeholder ([●]) in the source",
                FactStatus.NOT_APPLICABLE: "is printed as not applicable in the source",
            }.get(fact.status, "not found in any document")
            return Q(None, fact.chosen.ref if fact.chosen else key, name, unit, note=label)
        value, chosen = fact.value, fact.chosen
        if chosen is None:  # a usable fact always has a chosen source
            return Q(None, key, name, unit, note="not found in any document")
        if isinstance(value, bool) or not isinstance(value, Decimal):
            raise TypeError(f"{key} is not numeric: {value!r}")
        return Q(value, chosen.ref, name, unit or fact.unit, note=fact.note,
                 conflict=fact.status is FactStatus.CONFLICT)

    def text(self, key: str) -> str | None:
        fact = self.facts.get(key)
        return fact.value if fact is not None and fact.usable and isinstance(fact.value, str) else None

    def flag(self, key: str) -> bool | None:
        fact = self.facts.get(key)
        return fact.value if fact is not None and fact.usable and isinstance(fact.value, bool) else None

    def by_period(self, field_id: str) -> dict[str, Fact]:
        """{'FY2026': fact, '3M to 2026-06-30': fact} for one periodic field."""
        prefix = field_id + "@"
        return {key[len(prefix):]: fact for key, fact in self.facts.items() if key.startswith(prefix) and "#" not in key}

    def by_row(self, field_id: str) -> dict[str, Fact]:
        """{'Row name': fact} for one column of a table field ('rhp.peers.pe')."""
        prefix = field_id + "#"
        return {key[len(prefix):]: fact for key, fact in self.facts.items() if key.startswith(prefix)}
