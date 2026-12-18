"""What the graph remembers, and what a gate decides to do.

The saved state holds ids, hashes and the small records of what people decided. Documents, extracted fields and file
contents never enter it: they live in the content store and are named here by their SHA-256, so a checkpoint stays
small and carries nothing a trace could leak.
"""

from __future__ import annotations

import operator
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from ipo_note.audit.ledger import AuditAction

GATES = ("G0", "G1", "G2")


class RunValues(TypedDict, total=False):
    run_id: str
    label: str  # what the run is called on a screen (the issuer, once it is read; before that the pack's name)
    profile: str
    pack_root: str
    started_by: str
    started_at: str
    # the content store
    registry_sha: str
    fields_sha: str
    problems_sha: str
    # what the people decided; with the store's contents this is everything a result is worked out from
    board: str | None
    reviewer: dict[str, Any]
    snapshots: dict[str, Any]
    run_state: dict[str, Any]
    run_time: str  # the clock the working pass reads staleness from; fixed for the pass so replays agree
    # where the run is
    g0_iter: int
    g1_iter: int
    g2_iter: int
    g1_done: bool
    blocked: str | None  # why a result cannot be worked out yet (for example the board is not stated)
    rejection: dict[str, str] | None  # the last answer a gate refused, for the screen
    fingerprint: str | None
    version: int  # the number of the latest rendered bundle; 0 before the first
    bundle: dict[str, Any] | None
    bundles: list[dict[str, Any]]  # every version rendered: number, files checksum, manifest key in the store
    makers: list[str]  # who decided something in this run: they may not check or approve it
    signoff: dict[str, Any]  # prepared, checked, approved: who, when, which bundle
    narrative: dict[str, Any] | None  # the model's checked summary (ipo_note.llm.types.Narrative), if one was drafted
    ai_checks: dict[str, Any] | None  # checked, advisory output only, absent in old checkpoints
    returns: list[dict[str, Any]]
    approved: bool
    timeline: Annotated[list[dict[str, Any]], operator.add]


@dataclass(frozen=True)
class Event:
    """One entry for the audit trail, written exactly once however often the gate is replayed."""

    action: AuditAction
    subject: str
    role: str
    detail: dict[str, object]
    key: str  # unique within the prompt it belongs to


@dataclass(frozen=True)
class Plan:
    """What an accepted answer does: the changes to the saved state and the entries for the trail."""

    update: dict[str, Any]
    events: tuple[Event, ...] = ()
    summary: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def stamp(stage: str, at: str, text: str, *, actor: str = "system", gate: str | None = None) -> dict[str, Any]:
    """One line of the run's timeline, as the run screen shows it."""
    entry: dict[str, Any] = {"stage": stage, "at": at, "text": text, "actor": actor}
    if gate is not None:
        entry["gate"] = gate
    return entry
