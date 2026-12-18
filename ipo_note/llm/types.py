"""What a language model contributed to a run, kept with the run so the note can show it and the trail explain it."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Narrative:
    """A short summary drafted by a model from public facts, every figure in it checked against those facts."""

    text: str
    model_id: str
    facts_sha256: str
    figures_checked: int
    at: str
