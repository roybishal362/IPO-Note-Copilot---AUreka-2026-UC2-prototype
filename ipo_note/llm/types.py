"""What a language model contributed to a run, kept with the run so the note can show it and the trail explain it."""

from __future__ import annotations

from dataclasses import dataclass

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


class AIChecks(Frozen):
    """Bound to the reviewed version, never an input to it."""

    fingerprint: str
    risks: RiskBrief | None = None
