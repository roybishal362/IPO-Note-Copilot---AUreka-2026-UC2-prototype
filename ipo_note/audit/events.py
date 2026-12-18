"""What gets written to the trail, and from what.

The pipeline is pure: it takes the people's decisions as input and gives a result. The trail is written by whoever runs
it (the command line today, the service tomorrow), through these functions, so that:

* every gate action in the saved state is recorded exactly once, however often the state is replayed (each carries a
  key made from its own content);
* a run records its fingerprint, the policy outcome and the findings that were open;
* every file a run produces is recorded with its SHA-256 and size, so a file handed to a committee can later be shown
  to be the one the run produced.

The entry's time is the ledger's clock, never a time a person supplied; what the person said they decided, and when,
is kept in the entry's detail.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from ipo_note.audit.ledger import AuditAction, AuditEntry, Ledger, file_digest
from ipo_note.pipeline import RunResult, RunState


def _key(prefix: str, payload: str) -> str:
    return f"{prefix}:{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:24]}"


def record_state(ledger: Ledger, state: RunState, *, actor: str, run: str | None = None) -> list[AuditEntry]:
    """Record the gate actions in the state that the trail has not seen yet; returns the entries added."""
    added: list[AuditEntry] = []

    def once(item: str, who: str, action: AuditAction, subject: str, detail: dict[str, object], role: str) -> None:
        entry = ledger.append_once(item, actor=who, action=action, subject=subject, role=role, run=run,
                                   detail=detail)
        if entry is not None:
            added.append(entry)

    c = state.confirmation
    if c is not None:
        conf_key = _key("g0", c.model_dump_json())
        once(conf_key, c.confirmed_by, AuditAction.POLICY_CONFIRMED, f"policy:{c.version}",
             {"version": c.version, "effective_date": c.effective_date.isoformat() if c.effective_date else None,
              "source_sha256": c.source_sha256, "stated_at": c.confirmed_at.isoformat(), "note": c.note,
              "readings": len(c.readings)}, "gate G0")
        for test_id, reading in sorted(c.readings.items()):
            once(f"reading:{conf_key}:{test_id}", c.confirmed_by, AuditAction.READING_ADOPTED, test_id,
                 {"reading": reading, "policy_version": c.version}, "gate G0")
    for d in state.decisions:
        once(_key("decision", d.model_dump_json()), d.decided_by, AuditAction.DECISION_RECORDED, d.test_id,
             {"status": d.status.value, "rationale": d.rationale, "stated_at": d.decided_at.isoformat(),
              "evidence": "; ".join(d.evidence) or None}, "reviewer")
    for r in state.resolutions:
        once(_key("resolution", r.model_dump_json()), r.resolved_by, AuditAction.EXCEPTION_RESOLVED, r.exception_id,
             {"kind": r.kind.value, "selected_value": r.selected_value, "source": r.source, "rationale": r.rationale,
              "finding_fingerprint": r.fingerprint[:16], "stated_at": r.resolved_at.isoformat()}, "gate G1")
    for test_id, note in sorted(state.notes.items()):
        once(_key("note", f"{test_id}\n{note}"), actor, AuditAction.NOTE_ADDED, test_id, {"note": note}, "reviewer")
    return added


def record_run(ledger: Ledger, result: RunResult, *, actor: str, profile: str,
               outputs: Sequence[Path] = ()) -> list[AuditEntry]:
    """Record a run and the files it produced. Call after the files are final (Excel re-saves the workbook)."""
    c, e = result.compliance.summary, result.exception_summary
    detail: dict[str, object] = {
        "profile": profile, "board": result.board, "tested_at": result.as_of.isoformat(),
        "policy_outcome": c.outcome, "can_approve": e.can_approve, "findings_total": e.total,
        "findings_open": e.open, "findings_blocking": len(e.blocking), "policy_fingerprint": c.fingerprint[:16]}
    recon = result.reconciliation
    if recon is not None:  # what was compared with the bank's own working, note and deck, and against which map
        compared = [v for v in recon.values if v.kind.value not in ("not_compared", "template_changed")]
        detail |= {"reference_documents": ", ".join(recon.documents), "reference_compared": len(compared),
                   "reference_differ": sum(1 for v in compared if v.differs),
                   "reference_map": (recon.map_sha256 or "")[:16], "reference_fingerprint": recon.fingerprint[:16]}
    added = [ledger.append(
        actor=actor, action=AuditAction.RUN_CREATED, subject=f"run-{result.fingerprint[:12]}", role="operator",
        run=result.fingerprint, detail=detail)]
    for path in outputs:
        added.append(ledger.append(
            actor=actor, action=AuditAction.OUTPUT_EXPORTED, subject=path.name, role="operator",
            run=result.fingerprint, detail={"sha256": file_digest(path), "bytes": path.stat().st_size}))
    return added
