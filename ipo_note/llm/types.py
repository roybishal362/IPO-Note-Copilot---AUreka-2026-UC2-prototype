"""What a language model contributed to a run, kept with the run so the note can show it and the trail explain it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ipo_note.records import Frozen


@dataclass(frozen=True)
class Narrative:
    """A short summary drafted by a model from public facts, every figure in it checked against those facts."""

    text: str
    model_id: str
    facts_sha256: str
    figures_checked: int
    at: str


class RiskSource(Frozen):
    risk_id: int
    doc_id: str
    page: int
    printed_page: str | None


class RiskBullet(Frozen):
    text: str
    sources: tuple[RiskSource, ...]
    quote: str


class RiskBrief(Frozen):
    bullets: tuple[RiskBullet, ...]
    dropped: tuple[str, ...]


class ReadingSource(Frozen):
    value: str
    doc_id: str
    page: int
    quote: str


class FieldCheck(Frozen):
    field: str
    label: str
    status: Literal["agree", "differs", "proposed"]
    code: ReadingSource | None
    ai: ReadingSource


class ReaderReport(Frozen):
    fields: tuple[FieldCheck, ...]
    dropped: dict[str, str]

    def count(self, status: str) -> int:
        return sum(f.status == status for f in self.fields)


class AIChecks(Frozen):
    """Bound to the reviewed version, never an input to it."""

    fingerprint: str
    risks: RiskBrief | None = None
    second_reader: ReaderReport | None = None

    def readings(self, status: str) -> list[FieldCheck]:
        return [f for f in self.second_reader.fields if f.status == status] if self.second_reader else []
