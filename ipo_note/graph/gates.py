"""The rules of the three gates, as pure functions of the saved state, an answer and the person giving it.

`plan` says what an answer does or why it is refused. It reads, it never writes: the graph's nodes apply what it
returns, and the engine calls it first on a copy.

Why an answer is checked *before* the graph is resumed. LangGraph keeps the value a person gave as a pending write of
the paused step. If the step then fails on it, every later resume re-reads the same value and fails the same way, and
the gate is stuck for good. So a refusal is decided here, up front, and the nodes treat an unexpected failure as one more
refusal instead of letting it escape.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from ipo_note.audit.ledger import AuditAction
from ipo_note.graph.actors import Actor, Step, role_names
from ipo_note.graph.commands import (
    AcknowledgeInfo,
    Approve,
    Check,
    CompleteG1,
    ConfirmG0,
    Decide,
    Note,
    Resolve,
    SetInputs,
    Submit,
    apply_changes,
    describe_changes,
    parse_command,
    reviewer_from_json,
    reviewer_to_json,
)
from ipo_note.graph.runtime import BundleChanged
from ipo_note.graph.state import Event, Plan, stamp
from ipo_note.graph.store import canonical_json, digest
from ipo_note.ingest.registry import BUILD_CLASS, OWNER, link_versions
from ipo_note.pipeline import PipelineError, RunState
from ipo_note.policy.engine import PolicyError, validate_confirmation
from ipo_note.records import (
    DocType,
    DocumentRecord,
    PolicyConfirmation,
    Resolution,
    ReviewerDecision,
    SnapshotRecord,
)
from ipo_note.verify.exceptions import acknowledge_info, apply_resolutions

if TYPE_CHECKING:
    from ipo_note.graph.runtime import Runtime

G1_ACTIONS = ("g1.resolve", "g1.acknowledge_info", "g1.decide", "g1.note", "g1.inputs", "g1.complete")
_STEP_OF: dict[str, Step] = {
    "g0.confirm": Step.G0, "g1.resolve": Step.G1, "g1.acknowledge_info": Step.G1, "g1.decide": Step.G1,
    "g1.note": Step.G1, "g1.inputs": Step.G1, "g1.complete": Step.G1, "g2.submit": Step.SUBMIT,
    "g2.check": Step.CHECK, "g2.approve": Step.APPROVE}
_ITER = {"G0": "g0_iter", "G1": "g1_iter", "G2": "g2_iter"}


class CommandRejected(ValueError):
    """An answer the gate will not take, in words for the person who gave it. Never a crash."""


def _reason(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        return f"{where}: {first['msg']}" if where else str(first["msg"])
    return str(exc)


# ------------------------------------------------------------------------------------------------ the prompts


def signoff_step(values: Mapping[str, Any]) -> str:
    sign = values.get("signoff") or {}
    if not sign.get("prepared"):
        return "submit"
    return "check" if not sign.get("checked") else "approve"


_SIGNOFF_STEP = {"submit": Step.SUBMIT, "check": Step.CHECK, "approve": Step.APPROVE}


def make_token(values: Mapping[str, Any], gate: str, rt: Runtime) -> str:
    """Names one prompt. It changes whenever anything the prompt shows changes, so an answer to a screen that has
    since moved on (someone else answered, a file was re-rendered) is recognised and refused."""
    if gate == "G0":
        basis: list[Any] = [values.get("registry_sha"), rt.profile.files["policy"].sha256,
                            rt.profile.files["bank_params"].sha256]
    elif gate == "G1":
        basis = [rt.result_key(values), values.get("version", 0), values.get("blocked"), values.get("returns")]
    else:
        basis = [values.get("bundle"), values.get("signoff"), values.get("version")]
    return f"{gate}-{int(values.get(_ITER[gate], 0))}-{digest(canonical_json(basis))[:16]}"


def prompt(values: Mapping[str, Any], gate: str, rt: Runtime) -> dict[str, Any]:
    """What the paused graph tells its caller. It is small on purpose: a screen reads the detail from the views."""
    base: dict[str, Any] = {"gate": gate, "token": make_token(values, gate, rt), "run_id": values["run_id"]}
    if gate == "G0":
        return {**base, "awaiting": list(role_names(Step.G0)), "actions": ["g0.confirm"]}
    if gate == "G1":
        actions = ["g1.inputs"] if values.get("blocked") else list(G1_ACTIONS)
        return {**base, "awaiting": list(role_names(Step.G1)), "actions": actions,
                "version": int(values.get("version", 0)) + 1}
    step = signoff_step(values)
    bundle = values.get("bundle") or {}
    return {**base, "step": step, "awaiting": list(role_names(_SIGNOFF_STEP[step])), "actions": [f"g2.{step}"],
            "version": int(values.get("version", 0)), "bundle_sha256": bundle.get("sha256")}


# ------------------------------------------------------------------------------------------------ the entry


def plan(values: Mapping[str, Any], waiting: Mapping[str, Any], raw: Any, actor: Actor, now: datetime,
         rt: Runtime) -> Plan:
    """What `raw` does at the gate that is waiting, or `CommandRejected` and why."""
    try:
        command = parse_command(raw)
    except ValidationError as exc:
        raise CommandRejected(_reason(exc)) from exc
    if command.token != waiting["token"]:
        raise CommandRejected("This answer was given to a screen that has since changed. Reload the run and answer "
                              "again.")
    if command.kind not in waiting["actions"]:
        raise CommandRejected(f"The run is not waiting for that: at {waiting['gate']} it takes "
                              f"{', '.join(waiting['actions'])}.")
    step = _STEP_OF[command.kind]
    if not actor.may(step):
        raise CommandRejected(f"{actor.user_id} cannot do this: it needs the role {' or '.join(role_names(step))}.")
    handler = _HANDLERS[command.kind]
    try:
        return handler(values, command, actor, now, rt)
    except CommandRejected:
        raise
    except (ValueError, PipelineError, BundleChanged) as exc:  # a refusal from the engine, said plainly
        raise CommandRejected(_reason(exc)) from exc


def _trial(values: Mapping[str, Any], rt: Runtime) -> Any:
    """Work the run out as it would stand after the answer; the engine's own refusal becomes the answer's."""
    try:
        return rt.result(values)
    except (ValueError, PipelineError) as exc:
        raise CommandRejected(_reason(exc)) from exc


def _makers(values: Mapping[str, Any], actor: Actor) -> list[str]:
    return sorted({*(values.get("makers") or []), actor.user_id})


# ---------------------------------------------------------------------------------------------------- G0


def flagged_documents(records: Sequence[DocumentRecord]) -> list[DocumentRecord]:
    return [r for r in records if r.needs_confirmation and r.confirmed_by is None]


def confirmable_sha(rt: Runtime) -> str:
    """The checksum a reviewer confirms: the document the rules were transcribed from, or, when the profile has none
    (the synthetic demo), the transcribed rules file itself."""
    return rt.profile.policy.policy.source_sha256 or rt.profile.policy_checksum


def _g0(values: Mapping[str, Any], cmd: ConfirmG0, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    shown = rt.profile.files["bank_params"].sha256
    if cmd.bank_params_sha256 != shown:
        raise CommandRejected("The bank parameters are not the ones that were shown. Reload and look again.")
    expected = confirmable_sha(rt)
    if cmd.policy.source_sha256 != expected:
        raise CommandRejected(f"The checksum confirmed ({cmd.policy.source_sha256[:12]}...) is not the one the "
                              f"policy shows ({expected[:12]}...).")
    confirmation = PolicyConfirmation(
        version=cmd.policy.version, effective_date=cmd.policy.effective_date, source_sha256=cmd.policy.source_sha256,
        confirmed_by=actor.user_id, confirmed_at=now, note=cmd.policy.note, readings=dict(cmd.policy.readings))
    try:
        validate_confirmation(rt.profile.policy, confirmation)
    except PolicyError as exc:
        raise CommandRejected(str(exc)) from exc

    records = {r.doc_id: r for r in rt.records(values)}
    answers = {a.doc_id: a for a in cmd.documents}
    if len(answers) != len(cmd.documents):
        raise CommandRejected("A document is answered twice.")
    unknown = sorted(set(answers) - set(records))
    if unknown:
        raise CommandRejected(f"No such document in this run: {', '.join(unknown)}.")
    flagged = {r.doc_id for r in flagged_documents(list(records.values()))}
    unanswered = sorted(flagged - set(answers))
    if unanswered and not cmd.confirm_remaining_documents:
        names = ", ".join(records[i].file_name for i in unanswered[:6]) + (" ..." if len(unanswered) > 6 else "")
        raise CommandRejected(f"{len(unanswered)} document(s) still need a decision: {names}. Decide each one, or "
                              "confirm the rest as classified.")
    events: list[Event] = []
    decided: dict[str, DocumentRecord | None] = {}  # None: left out
    for doc_id in sorted(flagged | set(answers)):
        record = records[doc_id]
        answer = answers.get(doc_id)
        if answer is None or answer.decision == "confirm":
            if record.doc_type is DocType.UNKNOWN:
                raise CommandRejected(f"{record.file_name}: say what it is, or leave it out; an unknown document "
                                      "cannot be confirmed as it is.")
            if doc_id not in flagged:
                raise CommandRejected(f"{record.file_name} does not need confirming.")
            decided[doc_id] = record.model_copy(update={"needs_confirmation": False, "confirmed_by": actor.user_id,
                                                        "confirmed_at": now})
            how = "confirmed as classified" if answer is not None else "confirmed with the rest"
            events.append(_classified(record, decided[doc_id], how, None))
        elif answer.decision == "reclassify":
            assert answer.doc_type is not None
            changed = record.model_copy(update={
                "doc_type": answer.doc_type, "build_class": BUILD_CLASS[answer.doc_type],
                "owner": OWNER[answer.doc_type], "needs_confirmation": False, "confirmed_by": actor.user_id,
                "confirmed_at": now,
                "classification_basis": (*record.classification_basis,
                                         f"reclassified from {record.doc_type.value} by {actor.user_id}")})
            decided[doc_id] = changed
            events.append(_classified(record, changed, "reclassified", answer.reason))
        else:
            decided[doc_id] = None
            events.append(_classified(record, None, "left out", answer.reason))
    kept: list[DocumentRecord] = []
    for doc_id, record in records.items():
        if doc_id not in decided:
            kept.append(record)
        elif (changed_record := decided[doc_id]) is not None:
            kept.append(changed_record)
    new_records = link_versions(kept)
    registry_sha = rt.put_registry(new_records)
    state = RunState.model_validate(values.get("run_state") or {}).model_copy(update={"confirmation": confirmation})
    events.insert(0, Event(AuditAction.POLICY_CONFIRMED, f"policy:{confirmation.version}", "gate G0", {
        "version": confirmation.version,
        "effective_date": confirmation.effective_date.isoformat() if confirmation.effective_date else None,
        "source_sha256": confirmation.source_sha256, "bank_params_sha256": shown,
        "note": confirmation.note, "readings": len(confirmation.readings)}, "policy"))
    for i, (test_id, reading) in enumerate(sorted(confirmation.readings.items()), start=1):
        events.insert(i, Event(AuditAction.READING_ADOPTED, test_id, "gate G0",
                               {"reading": reading, "policy_version": confirmation.version}, f"reading:{test_id}"))
    left_out = sum(1 for v in decided.values() if v is None)
    events.append(Event(AuditAction.GATE_COMPLETED, "G0", "gate G0", {
        "documents_confirmed": sum(1 for v in decided.values() if v is not None), "documents_left_out": left_out,
        "readings_adopted": len(confirmation.readings)}, "complete"))
    return Plan(
        update={"run_state": state.model_dump(mode="json"), "registry_sha": registry_sha, "rejection": None,
                "g0_iter": int(values.get("g0_iter", 0)) + 1},
        events=tuple(events),
        summary=f"Policy {confirmation.version} confirmed by {actor.user_id}; {len(decided) - left_out} document(s) "
                f"confirmed, {left_out} left out")


def _classified(before: DocumentRecord, after: DocumentRecord | None, how: str, reason: str | None) -> Event:
    return Event(AuditAction.DOCUMENT_CLASSIFIED, before.doc_id, "gate G0", {
        "decision": how, "file_name": before.file_name, "sha256": before.sha256[:16],
        "from_type": before.doc_type.value, "from_class": before.build_class.value,
        "to_type": after.doc_type.value if after else None, "to_class": after.build_class.value if after else None,
        "reason": reason}, f"doc:{before.doc_id}")


# ---------------------------------------------------------------------------------------------------- G1


def _g1_commit(values: Mapping[str, Any], actor: Actor, changes: dict[str, Any], events: Sequence[Event],
               summary: str, rt: Runtime, *, done: bool = False) -> Plan:
    """An accepted G1 answer: the run is worked out as it would stand, and only then is the answer taken."""
    candidate = {**values, **changes}
    result = _trial(candidate, rt)
    update = {**changes, "blocked": None, "rejection": None, "fingerprint": result.fingerprint,
              "makers": _makers(values, actor), "g1_iter": int(values.get("g1_iter", 0)) + 1, "g1_done": done}
    return Plan(update=update, events=tuple(events), summary=summary)


def _run_state(values: Mapping[str, Any]) -> RunState:
    return RunState.model_validate(values.get("run_state") or {})


def _resolve(values: Mapping[str, Any], cmd: Resolve, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    if values.get("blocked"):
        raise CommandRejected(str(values["blocked"]))
    result = rt.result(values)
    found = next((e for e in result.exceptions if e.exception_id == cmd.exception_id), None)
    if found is None:
        raise CommandRejected(f"{cmd.exception_id}: no such finding in this run.")
    if cmd.fingerprint != found.fingerprint:
        raise CommandRejected(f"{cmd.exception_id} has changed since it was opened. Reload and decide again.")
    resolution = Resolution(
        exception_id=found.exception_id, fingerprint=found.fingerprint, kind=cmd.resolution,
        selected_value=cmd.selected_value, rationale=cmd.rationale, source=cmd.source, resolved_by=actor.user_id,
        resolved_at=now)
    apply_resolutions([found], [resolution])  # the finding's own rules for what it accepts
    state = _run_state(values)
    new = state.model_copy(update={"resolutions": (*state.resolutions, resolution)})
    event = _resolved_event(resolution, found.severity, found.category.value)
    return _g1_commit(values, actor, {"run_state": new.model_dump(mode="json")}, [event],
                      f"{actor.user_id} resolved {found.exception_id}: {found.title}", rt)


def _resolved_event(r: Resolution, severity: str, category: str) -> Event:
    return Event(AuditAction.EXCEPTION_RESOLVED, r.exception_id, "gate G1", {
        "kind": r.kind.value, "selected_value": r.selected_value, "source": r.source, "rationale": r.rationale,
        "finding_fingerprint": r.fingerprint[:16], "severity": severity, "category": category,
        "stated_at": r.resolved_at.isoformat()}, f"res:{r.exception_id}")


def _acknowledge(values: Mapping[str, Any], cmd: AcknowledgeInfo, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    if values.get("blocked"):
        raise CommandRejected(str(values["blocked"]))
    result = rt.result(values)
    resolutions = acknowledge_info(result.exceptions, reason=cmd.rationale, by=actor.user_id, at=now)
    if not resolutions:
        raise CommandRejected("There are no open information items to acknowledge.")
    state = _run_state(values)
    new = state.model_copy(update={"resolutions": (*state.resolutions, *resolutions)})
    events = [_resolved_event(r, "info", "information") for r in resolutions]
    return _g1_commit(values, actor, {"run_state": new.model_dump(mode="json")}, events,
                      f"{actor.user_id} acknowledged {len(resolutions)} information item(s)", rt)


def _decide(values: Mapping[str, Any], cmd: Decide, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    if values.get("blocked"):
        raise CommandRejected(str(values["blocked"]))
    decision = ReviewerDecision(test_id=cmd.test_id, status=cmd.status, rationale=cmd.rationale,
                                decided_by=actor.user_id, decided_at=now, evidence=cmd.evidence)
    state = _run_state(values)
    new = state.model_copy(update={"decisions": (*state.decisions, decision)})
    event = Event(AuditAction.DECISION_RECORDED, decision.test_id, "gate G1", {
        "status": decision.status.value, "rationale": decision.rationale, "stated_at": now.isoformat(),
        "evidence": "; ".join(decision.evidence) or None}, f"decision:{decision.test_id}")
    return _g1_commit(values, actor, {"run_state": new.model_dump(mode="json")}, [event],
                      f"{actor.user_id} concluded {decision.test_id}: {decision.status.label}", rt)


def _note(values: Mapping[str, Any], cmd: Note, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    if values.get("blocked"):
        raise CommandRejected(str(values["blocked"]))
    state = _run_state(values)
    new = state.model_copy(update={"notes": {**state.notes, cmd.test_id: cmd.note}})
    event = Event(AuditAction.NOTE_ADDED, cmd.test_id, "gate G1", {"note": cmd.note}, f"note:{cmd.test_id}")
    return _g1_commit(values, actor, {"run_state": new.model_dump(mode="json")}, [event],
                      f"{actor.user_id} added a note on {cmd.test_id}", rt)


def _inputs(values: Mapping[str, Any], cmd: SetInputs, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    before = reviewer_from_json(values.get("reviewer") or {})
    after = apply_changes(before, cmd.changes)
    shown = describe_changes(before, after)
    changes: dict[str, Any] = {}
    detail: dict[str, object] = {**{k: v[:400] for k, v in shown.items()}, "reason": cmd.reason}
    if after != before:
        changes["reviewer"] = reviewer_to_json(after)
    if cmd.board is not None and cmd.board != values.get("board"):
        changes["board"] = cmd.board
        detail["board"] = f"{values.get('board') or 'not stated'} -> {cmd.board}"
    if cmd.snapshots:
        snaps = dict(values.get("snapshots") or {})
        for name, entry in cmd.snapshots.items():
            if entry.retrieved_at > now + timedelta(minutes=5):
                raise CommandRejected(f"The {name} reading is dated in the future.")
            record = SnapshotRecord(source_url=entry.source_url, retrieved_at=entry.retrieved_at,
                                    entered_by=actor.user_id)
            snaps[name] = record.model_dump(mode="json")
            detail[f"{name}_source"] = entry.source_url[:400]
            detail[f"{name}_read_at"] = entry.retrieved_at.isoformat()
        if snaps != (values.get("snapshots") or {}):
            changes["snapshots"] = snaps
    if not changes:
        raise CommandRejected("Nothing would change: those are the entries already made.")
    event = Event(AuditAction.INPUT_ENTERED, "reviewer.inputs", "gate G1", detail, "inputs")
    return _g1_commit(values, actor, changes, [event], f"{actor.user_id} entered {', '.join(sorted(detail)[:4])}", rt)


def _complete(values: Mapping[str, Any], cmd: CompleteG1, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    if values.get("blocked"):
        raise CommandRejected(str(values["blocked"]))
    result = rt.result(values)
    s = result.exception_summary
    if s.blocking:
        titles = {e.exception_id: e.title for e in result.exceptions}
        shown = "; ".join(f"{i}: {titles.get(i, '')}" for i in s.blocking[:4])
        raise CommandRejected(f"{len(s.blocking)} critical finding(s) are still open ({shown}). Resolve them, or "
                              "accept them with a reason, before the review is complete.")
    open_major = s.by_severity.get("open_major", 0)
    if open_major and not (cmd.note and len(cmd.note.strip()) >= 10):
        raise CommandRejected(f"{open_major} major finding(s) are still open. Resolve them, or say why they stay "
                              "open.")
    event = Event(AuditAction.GATE_COMPLETED, "G1", "gate G1", {
        "findings_total": s.total, "findings_open": s.open, "open_major": open_major,
        "open_minor": s.by_severity.get("open_minor", 0), "policy_outcome": result.compliance.summary.outcome,
        "run_fingerprint": result.fingerprint[:16], "note": cmd.note}, "complete")
    plan_ = _g1_commit(values, actor, {}, [event],
                       f"{actor.user_id} completed the review ({s.open} finding(s) left open)", rt, done=True)
    return plan_


# ---------------------------------------------------------------------------------------------------- G2


def _bundle(values: Mapping[str, Any], sha: str, rt: Runtime, *, signing: bool = True) -> dict[str, Any]:
    """The files this answer is about. Signing needs them to be exactly as rendered; sending the run back does not,
    because changed files are the very reason to send it back."""
    bundle = values.get("bundle")
    if not bundle:
        raise CommandRejected("Nothing has been rendered yet.")
    if sha != bundle["sha256"]:
        raise CommandRejected("Those are not the files that were rendered for this step. Reload and look again.")
    if signing:
        try:
            rt.verify_bundle(values["run_id"], bundle)
        except BundleChanged as exc:
            raise CommandRejected(f"{exc}. Nothing can be signed off on files that no longer match what was "
                                  "rendered; return the run so it is rendered again.") from exc
    result: dict[str, Any] = dict(bundle)
    return result


def _barred(values: Mapping[str, Any], actor: Actor, *, also: Sequence[str] = ()) -> None:
    """Whoever decided anything in this run, and whoever signed an earlier step, may not sign a later one."""
    makers = set(values.get("makers") or [])
    if actor.user_id in makers:
        raise CommandRejected(f"{actor.user_id} took part in preparing this run (an entry, a decision or the "
                              "submission), so a different person must sign it off.")
    if actor.user_id in also:
        raise CommandRejected(f"{actor.user_id} already signed an earlier step; a different person must do this one.")


def _signed(actor: Actor, now: datetime, bundle: Mapping[str, Any], comment: str | None) -> dict[str, Any]:
    return {"by": actor.user_id, "at": now.isoformat(timespec="seconds"), "comment": comment,
            "bundle_sha256": bundle["sha256"], "version": bundle["version"]}


def _signoff_event(action: AuditAction, role: str, bundle: Mapping[str, Any], comment: str | None,
                   extra: Mapping[str, object] | None = None) -> Event:
    detail: dict[str, object] = {"bundle_sha256": bundle["sha256"], "version": bundle["version"],
                                 "run_fingerprint": str(bundle["fingerprint"])[:16], "comment": comment,
                                 **(extra or {})}
    return Event(action, f"bundle-v{bundle['version']}", role, detail, f"{action.value}:{bundle['sha256'][:12]}")


def _submit(values: Mapping[str, Any], cmd: Submit, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    returning = cmd.verdict == "return"
    bundle = _bundle(values, cmd.bundle_sha256, rt, signing=not returning)
    if returning:  # the preparer takes the work back before anyone has been asked to sign it
        taken = _return(values, actor, "submit", cmd.comment or "", bundle, now)
        return replace(taken, update={**taken.update, "makers": _makers(values, actor)})
    if not bundle["can_approve"]:
        raise CommandRejected(f"{bundle['open_critical']} critical finding(s) are open in these files; they cannot "
                              "go for sign-off.")
    sign = dict(values.get("signoff") or {})
    prepared = _signed(actor, now, bundle, cmd.comment)
    sign["prepared"] = prepared
    event = _signoff_event(AuditAction.SIGNOFF_PREPARED, "preparer", bundle, cmd.comment)
    return Plan(update={"signoff": sign, "makers": _makers(values, actor), "rejection": None,
                        "g2_iter": int(values.get("g2_iter", 0)) + 1},
                events=(event,), summary=f"{actor.user_id} submitted version {bundle['version']} for checking")


def _check(values: Mapping[str, Any], cmd: Check, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    bundle = _bundle(values, cmd.bundle_sha256, rt, signing=cmd.verdict != "return")
    _barred(values, actor)
    if cmd.verdict == "return":
        return _return(values, actor, "check", cmd.comment or "", bundle, now)
    sign = dict(values.get("signoff") or {})
    sign["checked"] = _signed(actor, now, bundle, cmd.comment)
    event = _signoff_event(AuditAction.SIGNOFF_CHECKED, "checker", bundle, cmd.comment)
    return Plan(update={"signoff": sign, "rejection": None, "g2_iter": int(values.get("g2_iter", 0)) + 1},
                events=(event,), summary=f"{actor.user_id} checked version {bundle['version']}")


def _approve(values: Mapping[str, Any], cmd: Approve, actor: Actor, now: datetime, rt: Runtime) -> Plan:
    bundle = _bundle(values, cmd.bundle_sha256, rt, signing=cmd.verdict != "return")
    checked_by = ((values.get("signoff") or {}).get("checked") or {}).get("by")
    _barred(values, actor, also=[checked_by] if checked_by else [])
    if cmd.verdict == "return":
        return _return(values, actor, "approve", cmd.comment or "", bundle, now)
    if not bundle["can_approve"]:
        raise CommandRejected("Critical findings are open in these files; they cannot be approved.")
    report = rt.ledger_report()
    if not report.ok:
        raise CommandRejected("The audit trail does not verify, so an approval could not be recorded in a trail that "
                              f"can be relied on: {report.describe()}")
    sign = dict(values.get("signoff") or {})
    sign["approved"] = _signed(actor, now, bundle, cmd.comment)
    events = (_signoff_event(AuditAction.SIGNOFF_APPROVED, "approver", bundle, cmd.comment,
                             {"ledger_entries_before": report.entries, "ledger_head_before": report.head}),
              Event(AuditAction.GATE_COMPLETED, "G2", "gate G2", {
                  "version": bundle["version"], "bundle_sha256": bundle["sha256"],
                  "prepared_by": (sign.get("prepared") or {}).get("by"), "checked_by": checked_by,
                  "approved_by": actor.user_id}, "complete"))
    return Plan(update={"signoff": sign, "approved": True, "rejection": None,
                        "g2_iter": int(values.get("g2_iter", 0)) + 1},
                events=events, summary=f"{actor.user_id} approved version {bundle['version']}")


def _return(values: Mapping[str, Any], actor: Actor, step: str, reason: str, bundle: Mapping[str, Any],
            now: datetime) -> Plan:
    """Send the run back to the preparer. The files that were rendered stay as they are; the next render is the next
    version, and the sign-offs given on these files do not carry over to it."""
    history = [*(values.get("returns") or []),
               {"version": bundle["version"], "by": actor.user_id, "step": step, "reason": reason,
                "at": now.isoformat(timespec="seconds")}]
    role = {"submit": "preparer", "check": "checker", "approve": "approver"}[step]
    event = _signoff_event(AuditAction.SIGNOFF_REJECTED, role, bundle, reason,
                           {"returned_at_step": step, "returned_to": "gate G1"})
    return Plan(update={"signoff": {}, "returns": history, "g1_done": False, "rejection": None,
                        "g2_iter": int(values.get("g2_iter", 0)) + 1},
                events=(event,), summary=f"{actor.user_id} returned version {bundle['version']}: {reason}")


_Handler = Callable[[Mapping[str, Any], Any, Actor, datetime, Any], Plan]
_HANDLERS: dict[str, _Handler] = {
    "g0.confirm": _g0, "g1.resolve": _resolve, "g1.acknowledge_info": _acknowledge, "g1.decide": _decide,
    "g1.note": _note, "g1.inputs": _inputs, "g1.complete": _complete, "g2.submit": _submit, "g2.check": _check,
    "g2.approve": _approve}


def timeline_for(plan_: Plan, actor: Actor, gate: str, now: datetime) -> dict[str, Any]:
    return stamp(f"{gate.lower()}", now.isoformat(timespec="seconds"), plan_.summary, actor=actor.user_id, gate=gate)
