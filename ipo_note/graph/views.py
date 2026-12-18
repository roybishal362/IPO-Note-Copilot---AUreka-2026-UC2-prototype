"""What each gate shows the person who has to answer it, as plain data a screen can draw.

Views only read. They are worked out from the saved state and the store each time they are asked for, so they can never
show something the run does not hold. Every view carries the prompt's token: the answer must hand it back.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ipo_note.graph import gates
from ipo_note.ingest.registry import BUILD_CLASS
from ipo_note.llm.reader import current_report
from ipo_note.llm.types import AIChecks
from ipo_note.policy.engine import readings_to_adopt
from ipo_note.records import ComplianceStatus, DocType
from ipo_note.settings import LLMMode

if TYPE_CHECKING:
    from ipo_note.graph.runtime import Runtime

_TYPES = tuple(sorted(t.value for t in DocType if t is not DocType.UNKNOWN))


def g0_view(values: Mapping[str, Any], rt: Runtime) -> dict[str, Any]:
    p, bank = rt.profile.policy.policy, rt.profile.bank
    today = rt.clock().date()
    age = (today - bank.as_of).days
    limit = rt.profile.run.staleness_days_bank_params
    records = rt.records(values)
    flagged = gates.flagged_documents(records)
    llm = rt.profile.effective_llm_mode(rt.settings)
    return {
        "gate": "G0", "token": gates.make_token(values, "G0", rt),
        "policy": {"name": p.name, "synthetic": p.synthetic, "version": p.version,
                   "effective_date": p.effective_date.isoformat() if p.effective_date else None,
                   "source_sha256": p.source_sha256, "rules_file_sha256": rt.profile.policy_checksum,
                   "confirm_sha256": gates.confirmable_sha(rt), "transcribed_by": p.transcribed_by,
                   "transcribed_on": p.transcribed_on.isoformat(), "not_specified": list(p.not_specified),
                   # the transcription does not state them: the reviewer types what the paper says
                   "version_to_enter": p.version is None, "effective_date_to_enter": p.effective_date is None},
        "readings": [{"test_id": c.test_id, "board": c.board, "title": c.title, "clause": c.clause,
                      "options": [{"definition": d, "label": label} for d, label in c.options], "proposed": c.proposed}
                     for c in readings_to_adopt(rt.profile.policy)],
        "bank_params": {"as_of": bank.as_of.isoformat(), "owner": bank.owner, "source": bank.source,
                        "synthetic": bank.synthetic, "unit": bank.unit.value, "age_days": age, "max_age_days": limit,
                        "stale": age > limit, "sha256": rt.profile.files["bank_params"].sha256},
        "documents": [{"doc_id": r.doc_id, "file_name": r.file_name, "relative_path": r.relative_path,
                       "doc_type": r.doc_type.value, "build_class": r.build_class.value, "pack_label": r.pack_label,
                       "basis": list(r.classification_basis), "version_or_date": r.version_or_date,
                       "scanned_pages": r.scanned_pages, "pii_hits": dict(r.pii_hits),
                       "hidden_sheets_skipped": r.hidden_sheets_skipped, "needs_confirmation": r.needs_confirmation,
                       "confirmed_by": r.confirmed_by, "reaches_a_model": r.build_class.model_allowed
                       and r.confirmed_by is not None and llm is LLMMode.BEDROCK}
                      for r in sorted(records, key=lambda r: r.doc_id)],
        "flagged": [r.doc_id for r in flagged],
        "allowed_types": [{"doc_type": t, "build_class": BUILD_CLASS[DocType(t)].value} for t in _TYPES],
        "model_use": {"mode": llm.value, "classes_that_may_reach_a_model": ["public"]},
        "rejection": values.get("rejection")}


def g1_view(values: Mapping[str, Any], rt: Runtime) -> dict[str, Any]:
    base: dict[str, Any] = {
        "gate": "G1", "token": gates.make_token(values, "G1", rt), "version": int(values.get("version", 0)) + 1,
        "blocked": values.get("blocked"), "rejection": values.get("rejection"),
        "returned": (values.get("returns") or [None])[-1], "makers": list(values.get("makers") or []),
        "reviewer": values.get("reviewer"), "snapshots": values.get("snapshots") or {},
        "board_chosen": values.get("board")}
    if values.get("blocked"):
        return {**base, "exceptions": [], "decisions_needed": [], "can_complete": False,
                "complete_blockers": [str(values["blocked"])], "needs_note": False}
    result = rt.result(values)
    if raw := values.get("ai_checks"):
        reader = current_report(result, AIChecks.model_validate(raw).second_reader)
        if reader:
            differs = [f.model_dump(mode="json") for f in reader.fields if f.status == "differs"]
            if differs:
                base["ai_cross_checks"] = differs
    s = result.exception_summary
    c = result.compliance.summary
    needed = [{"test_id": t.test_id, "title": t.title, "clause": t.clause, "reason": t.note or t.blocked_reason}
              for t in result.compliance.tests
              if t.computed is ComplianceStatus.MANUAL_REVIEW and t.decision is None]
    unclassified = []
    book = result.calc.anchor
    if book is not None:
        total = sum(i.shares for i in book.investors) or 1
        unclassified = [{"key": i.key, "label": i.label, "shares": int(i.shares),
                         "share_pct": round(float(i.shares) * 100 / float(total), 2)}
                        for i in book.with_origin("unclassified")]
    open_major = s.by_severity.get("open_major", 0)
    return {
        **base, "fingerprint": result.fingerprint, "board": result.board, "as_of": result.as_of.isoformat(),
        "as_of_basis": result.as_of_basis,
        "compliance": {"headline": c.headline, "outcome": c.outcome, "provisional_outcome": c.provisional_outcome,
                       "counts": c.counts, "conditions": list(c.conditions), "deviations": list(c.deviations),
                       "manual_reviews": list(c.manual_reviews), "ceiling": c.ceiling,
                       "strictest_condition": c.strictest_condition, "approval": c.approval,
                       "blocked_reason": c.blocked_reason},
        "summary": s.model_dump(mode="json"),
        "exceptions": [e.model_dump(mode="json") for e in result.exceptions],
        "decisions_needed": needed, "anchor_unclassified": unclassified,
        "can_complete": not s.blocking, "needs_note": bool(open_major),
        "complete_blockers": [f"{i}" for i in s.blocking]}


def g2_view(values: Mapping[str, Any], rt: Runtime) -> dict[str, Any]:
    bundle = values.get("bundle") or {}
    sign = values.get("signoff") or {}
    makers = list(values.get("makers") or [])
    files_ok, problem = True, None
    try:
        if bundle:
            rt.verify_bundle(values["run_id"], bundle)
    except Exception as exc:  # noqa: BLE001 - the view reports it; the gate refuses the sign-off
        files_ok, problem = False, str(exc)
    report = rt.ledger_report()
    checked_by = (sign.get("checked") or {}).get("by")
    return {
        "gate": "G2", "token": gates.make_token(values, "G2", rt), "step": gates.signoff_step(values),
        "version": int(values.get("version", 0)), "bundle": bundle, "files_intact": files_ok,
        "files_problem": problem, "signoff": sign, "makers": makers,
        "barred_from_checking": makers, "barred_from_approving": sorted({*makers, *([checked_by] if checked_by else [])}),
        "returns": list(values.get("returns") or []), "rejection": values.get("rejection"),
        "ledger": {"ok": report.ok, "entries": report.entries, "head": report.head, "text": report.describe()}}


def view(values: Mapping[str, Any], gate: str, rt: Runtime) -> dict[str, Any]:
    return {"G0": g0_view, "G1": g1_view, "G2": g2_view}[gate](values, rt)

