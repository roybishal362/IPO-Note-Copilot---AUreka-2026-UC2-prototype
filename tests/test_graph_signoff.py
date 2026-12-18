"""Gate G2 of the run graph (preparer, checker, approver: three different people) and how a run survives a failed
step, a changed file and a broken audit trail. Synthetic Demo Optics pack throughout."""

from __future__ import annotations

import json
from typing import Any

import pytest
from graph_fixtures import (
    ASHA,
    BEN,
    DUO,
    MEERA,
    PAT,
    RAVI,
    ZOE,
    Rig,
    Rigs,
    build_rig,
    complete,
    entries,
    refuse,
    settle,
    signoff,
    to_g1,
)
from langsmith import tracing_context
from langsmith.utils import tracing_is_enabled

from ipo_note.audit.ledger import AuditAction
from ipo_note.config.loader import load_profile
from ipo_note.graph import gates
from ipo_note.graph.actors import Actor, Role
from ipo_note.graph.engine import NotWaiting, RunStatus
from ipo_note.graph.gates import CommandRejected
from ipo_note.graph.state import Event
from ipo_note.settings import load_settings


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


@pytest.fixture(scope="module")
def built(tmp_path_factory, profile):
    """One run at the start of G2: Asha did the review, Ben added a note at G1, version 1 is rendered."""
    base = tmp_path_factory.mktemp("signoff")
    rig = build_rig(base / "g2", profile)
    st = to_g1(rig)
    st = rig.engine.answer(st.run_id, {"kind": "g1.note", "token": st.token, "test_id": "MB-MCAP",
                                       "note": "Valuation page re-read."}, BEN)
    complete(rig, settle(rig, st))
    rig.close()
    return {"g2": base / "g2"}


@pytest.fixture
def rigs(built, tmp_path, profile):
    pool = Rigs(tmp_path, profile, built)
    yield pool
    pool.close()


@pytest.fixture
def forked(rigs):
    return rigs.copy


def submit(rig: Rig, actor: Actor = ASHA, **kw: Any) -> RunStatus:
    st = rig.status()
    kw.setdefault("comment", "Ready for checking.")
    return rig.engine.answer(st.run_id, signoff("g2.submit", st, **kw), actor)


def check(rig: Rig, actor: Actor = RAVI, verdict: str = "pass", **kw: Any) -> RunStatus:
    st = rig.status()
    kw.setdefault("comment", "Every figure agrees with the working.")
    return rig.engine.answer(st.run_id, signoff("g2.check", st, verdict=verdict, **kw), actor)


def approve(rig: Rig, actor: Actor = MEERA, verdict: str = "approve", **kw: Any) -> RunStatus:
    st = rig.status()
    kw.setdefault("comment", "Approved for the committee.")
    return rig.engine.answer(st.run_id, signoff("g2.approve", st, verdict=verdict, **kw), actor)


def as_(actor: Actor, *roles: Role) -> Actor:
    """The same person holding other roles: separation of duties goes by the person, not by the role."""
    return actor.model_copy(update={"roles": tuple(sorted(roles))})


def file_of(rig: Rig, suffix: str) -> Any:
    st = rig.status()
    bundle = rig.values()["bundle"]
    name = next(f["name"] for f in bundle["files"] if f["name"].endswith(suffix))
    return rig.rt.version_dir(st.run_id, int(bundle["version"])) / name


# ------------------------------------------------------------------------------------------- the happy path


def test_g2_shows_the_rendered_files_and_who_may_not_sign(forked):
    rig = forked("g2")
    st = rig.status()
    assert (st.status, st.stage, st.step, st.actions, st.awaiting_roles, st.version) == (
        "awaiting", "G2", "submit", ("g2.submit",), ("preparer",), 1)
    view = rig.engine.view(st.run_id)
    json.dumps(view)
    bundle = view["bundle"]
    assert bundle["sha256"] == st.bundle_sha256 and bundle["version"] == 1 and view["files_intact"] is True
    assert bundle["can_approve"] is True and bundle["open_critical"] == 0 and len(bundle["files"]) >= 5
    assert {f["name"].rsplit(".", 1)[-1] for f in bundle["files"]} >= {"xlsx", "docx", "json"}
    assert view["makers"] == ["asha", "ben"] and view["barred_from_checking"] == ["asha", "ben"]
    assert view["ledger"]["ok"] is True and view["signoff"] == {}
    rendered = entries(rig, AuditAction.VERSION_RENDERED)
    assert len(rendered) == 1 and rendered[0].detail["bundle_sha256"] == bundle["sha256"]
    exported = entries(rig, AuditAction.OUTPUT_EXPORTED)
    assert sorted(e.subject for e in exported) == sorted(f["name"] for f in bundle["files"])
    assert {e.detail["sha256"] for e in exported} == {f["sha256"] for f in bundle["files"]}


def test_three_different_people_take_the_run_to_approved(forked):
    rig = forked("g2")
    rig.clock.advance(hours=1)
    st = submit(rig)
    assert (st.step, st.awaiting_roles) == ("check", ("checker",))
    rig.clock.advance(hours=1)
    st = check(rig)
    assert (st.step, st.awaiting_roles) == ("approve", ("approver",))
    rig.clock.advance(hours=1)
    st = approve(rig)
    assert st.status == "approved" and st.actions == () and st.awaiting_roles == ()
    sign = st.signoff
    assert [sign[k]["by"] for k in ("prepared", "checked", "approved")] == ["asha", "ravi", "meera"]
    assert sign["approved"]["at"] == "2026-10-14T15:00:00+05:30" and sign["approved"]["version"] == 1
    assert {sign[k]["bundle_sha256"] for k in sign} == {st.bundle_sha256}
    trail = {a: entries(rig, a) for a in (AuditAction.SIGNOFF_PREPARED, AuditAction.SIGNOFF_CHECKED,
                                          AuditAction.SIGNOFF_APPROVED)}
    assert [(t[0].actor, t[0].role) for t in trail.values()] == [
        ("asha", "preparer"), ("ravi", "checker"), ("meera", "approver")]
    assert all(len(t) == 1 and t[0].detail["bundle_sha256"] == st.bundle_sha256 for t in trail.values())
    approved = trail[AuditAction.SIGNOFF_APPROVED][0]
    assert approved.detail["ledger_entries_before"] == approved.seq - 1 and approved.detail["ledger_head_before"]
    done = [e for e in entries(rig, AuditAction.GATE_COMPLETED) if e.subject == "G2"][0]
    assert (done.detail["prepared_by"], done.detail["checked_by"], done.detail["approved_by"]) == (
        "asha", "ravi", "meera")
    assert rig.ledger.verify().ok
    assert [(r.status, r.version) for r in rig.engine.runs()] == [("approved", 1)]
    with pytest.raises(NotWaiting):  # an approved run is finished: nothing more can be said to it
        rig.engine.answer(st.run_id, signoff("g2.approve", st, verdict="approve"), MEERA)
    assert rig.engine.view(st.run_id)["gate"] == "G2"


# ------------------------------------------------------------------------------------- separation of duties


def test_each_step_needs_its_own_role(forked):
    rig = forked("g2")
    st = rig.status()
    for who in (RAVI, MEERA, ZOE):
        refuse(rig, signoff("g2.submit", st), who, "needs the role preparer")
    refuse(rig, signoff("g2.check", st, verdict="pass"), RAVI, "not waiting for that")  # nobody can skip a step
    st = submit(rig)
    for who in (PAT, MEERA, ZOE):
        refuse(rig, signoff("g2.check", st, verdict="pass"), who, "needs the role checker")
    st = check(rig)
    for who in (RAVI, PAT, ZOE):
        refuse(rig, signoff("g2.approve", st, verdict="approve"), who, "needs the role approver")


def test_nobody_who_prepared_the_run_may_check_or_approve_it(forked):
    rig = forked("g2")
    st = submit(rig, PAT)
    assert rig.values()["makers"] == ["asha", "ben", "pat"]
    for who in ("asha", "ben", "pat"):  # the reviewer, the colleague who added a note, the one who submitted
        person = Actor(user_id=who, name=who.title(), roles=(Role.CHECKER, Role.APPROVER))
        refuse(rig, signoff("g2.check", st, verdict="pass"), person, f"{who} took part in preparing this run")
    st = check(rig)
    refuse(rig, signoff("g2.approve", st, verdict="approve"), as_(PAT, Role.APPROVER), "pat took part in preparing")


def test_the_checker_may_not_also_approve_even_holding_both_roles(forked):
    rig = forked("g2")
    submit(rig)
    st = check(rig, DUO)
    refuse(rig, signoff("g2.approve", st, verdict="approve"), DUO, "already signed an earlier step")
    assert approve(rig).status == "approved"


def test_a_sign_off_on_files_other_than_those_shown_is_refused(forked):
    rig = forked("g2")
    st = rig.status()
    refuse(rig, signoff("g2.submit", st, bundle_sha256="f" * 64), match="not the files that were rendered")
    st = submit(rig)
    refuse(rig, signoff("g2.check", st, verdict="return", comment="no"), RAVI, "returning the work needs the reason")
    refuse(rig, {**signoff("g2.check", st, verdict="pass"), "token": "G2-0-0000000000000000"}, RAVI,
           "screen that has since changed")


def test_the_gate_itself_refuses_files_with_open_critical_findings(forked):
    """No run can reach G2 with a critical finding open; the gate checks again all the same."""
    rig = forked("g2")
    values = rig.values()
    doctored = {**values, "bundle": {**values["bundle"], "can_approve": False, "open_critical": 2}}
    waiting = gates.prompt(doctored, "G2", rig.rt)
    with pytest.raises(CommandRejected, match="2 critical finding.s. are open in these files"):
        gates.plan(doctored, waiting, signoff("g2.submit", _status(waiting, doctored)), ASHA, rig.clock.now, rig.rt)
    signed = {"by": "x", "at": "2026-10-14T12:00:00+05:30", "comment": None,
              "bundle_sha256": values["bundle"]["sha256"], "version": 1}
    doctored = {**doctored, "signoff": {"prepared": signed, "checked": {**signed, "by": "ravi"}}}
    waiting = gates.prompt(doctored, "G2", rig.rt)
    with pytest.raises(CommandRejected, match="cannot be approved"):
        gates.plan(doctored, waiting, signoff("g2.approve", _status(waiting, doctored), verdict="approve"), MEERA,
                   rig.clock.now, rig.rt)


def _status(waiting: dict[str, Any], values: dict[str, Any]) -> Any:
    class _St:
        token = waiting["token"]
        bundle_sha256 = values["bundle"]["sha256"]

    return _St()


# -------------------------------------------------------------------------------------------- sending back


def test_a_checker_sends_the_run_back_and_it_is_rendered_again_as_a_new_version(forked):
    rig = forked("g2")
    v1 = rig.values()["bundle"]
    submit(rig)
    rig.clock.advance(hours=1)
    st = check(rig, verdict="return", comment="The anchor table does not match the allotment letter.")
    assert (st.stage, st.version, st.signoff) == ("G1", 1, {})
    values = rig.values()
    assert values["returns"] == [{"version": 1, "by": "ravi", "step": "check", "at": "2026-10-14T13:00:00+05:30",
                                  "reason": "The anchor table does not match the allotment letter."}]
    assert values["run_time"].startswith("2026-10-14T13:00")  # worked out again, as of now
    assert rig.engine.view(st.run_id)["returned"]["by"] == "ravi"
    back = entries(rig, AuditAction.SIGNOFF_REJECTED)
    assert len(back) == 1 and (back[0].actor, back[0].role) == ("ravi", "checker")
    assert back[0].detail["returned_at_step"] == "check" and "anchor table" in back[0].detail["comment"]
    st = complete(rig, st)
    assert (st.stage, st.step, st.version) == ("G2", "submit", 2) and st.bundle_sha256 != v1["sha256"]
    rig.rt.verify_bundle(st.run_id, v1)  # version 1 is kept, as it was, beside version 2
    assert rig.rt.version_dir(st.run_id, 2).is_dir()
    submit(rig)
    assert check(rig).step == "approve"  # sending a version back is not a sign-off: the checker may check the next


def test_an_approver_sends_the_run_back_after_it_was_checked(forked):
    rig = forked("g2")
    submit(rig)
    check(rig)
    st = approve(rig, verdict="return", comment="The note needs the lock-in table before committee.")
    assert (st.stage, st.signoff) == ("G1", {}) and rig.values()["returns"][-1]["step"] == "approve"
    back = entries(rig, AuditAction.SIGNOFF_REJECTED)[0]
    assert (back.actor, back.role, back.detail["returned_at_step"]) == ("meera", "approver", "approve")
    assert not entries(rig, AuditAction.SIGNOFF_APPROVED)


def test_the_preparer_can_take_the_work_back_before_submitting(forked):
    rig = forked("g2")
    st = rig.status()
    refuse(rig, signoff("g2.submit", st, verdict="return", comment="oops"), match="returning the work needs the reason")
    st = submit(rig, PAT, verdict="return", comment="The issue size on page 1 is the pre-revision figure.")
    assert st.stage == "G1" and "pat" in rig.values()["makers"]
    back = entries(rig, AuditAction.SIGNOFF_REJECTED)[0]
    assert (back.actor, back.role, back.detail["returned_at_step"]) == ("pat", "preparer", "submit")


def test_files_changed_after_rendering_cannot_be_signed_but_the_run_can_be_sent_back(forked):
    rig = forked("g2")
    st = rig.status()
    path = file_of(rig, ".xlsx")
    path.write_bytes(path.read_bytes() + b"\0")
    view = rig.engine.view(st.run_id)
    assert view["files_intact"] is False and path.name in view["files_problem"]
    refuse(rig, signoff("g2.submit", st), match=f"{path.name} has changed since it was rendered")
    st = submit(rig, verdict="return", comment="The working file changed on disk after rendering.")
    st = complete(rig, st)
    assert st.version == 2 and rig.engine.view(st.run_id)["files_intact"] is True


def test_a_file_removed_before_approval_stops_the_approval_not_the_return(forked):
    rig = forked("g2")
    submit(rig)
    st = check(rig)
    path = file_of(rig, ".docx")
    path.unlink()
    refuse(rig, signoff("g2.approve", st, verdict="approve"), MEERA, f"{path.name} is no longer in the run's folder")
    assert approve(rig, verdict="return", comment="A file of the pack is missing from the folder.").stage == "G1"


def test_an_approval_is_refused_while_the_audit_trail_does_not_verify(forked):
    rig = forked("g2")
    submit(rig)
    st = check(rig)
    trail = rig.root / "private" / "audit.jsonl"
    lines = trail.read_text(encoding="utf-8").splitlines(keepends=True)
    entry = json.loads(lines[1])
    entry["subject"] = entry["subject"] + "-edited"
    lines[1] = json.dumps(entry, ensure_ascii=False) + "\n"
    trail.write_text("".join(lines), encoding="utf-8", newline="\n")
    assert rig.engine.view(st.run_id)["ledger"]["ok"] is False
    refuse(rig, signoff("g2.approve", st, verdict="approve"), MEERA, "audit trail does not verify")
    assert not entries(rig, AuditAction.SIGNOFF_APPROVED)


# ---------------------------------------------------------------------------------- failures and the machine


def test_a_render_that_fails_is_retried_as_the_same_version(rigs):
    rig = rigs.copy("g2", failures={"render": 1})
    submit(rig)
    st = check(rig, verdict="return", comment="Please render it again after the fix.")
    st = complete(rig, st)
    assert st.status == "failed" and st.stage == "render" and "printer is on fire" in (st.error or "")
    assert entries(rig, AuditAction.RUN_FAILED)[0].subject == "render"
    st = rig.engine.resume(st.run_id, ASHA)
    assert (st.status, st.stage, st.version) == ("awaiting", "G2", 2)
    assert len(entries(rig, AuditAction.VERSION_RENDERED)) == 2  # version 1 and version 2, each once


def test_a_workbook_whose_formulas_disagree_with_the_engine_is_never_offered_for_sign_off(rigs):
    rig = rigs.copy("g2", failures={"parity": 1})
    submit(rig)
    st = complete(rig, check(rig, verdict="return", comment="Render once more after the review."))
    assert st.status == "failed" and "Working!C12" in (st.error or "") and st.bundle_sha256 == rig.values()["bundle"][
        "sha256"] and st.version == 1
    st = rig.engine.resume(st.run_id, ASHA)
    assert (st.stage, st.version) == ("G2", 2)


def test_no_trace_leaves_the_machine_even_when_the_caller_has_tracing_on(forked):
    rig = forked("g2")
    with tracing_context(enabled=True):
        assert tracing_is_enabled()  # the switch the engine must override is really on
        submit(rig)
        complete(rig, check(rig, verdict="return", comment="Render once more after the review."))
    assert rig.traced == [False]


def test_an_event_replayed_after_a_crash_is_written_once(forked):
    rig = forked("g2")
    event = Event(AuditAction.NOTE_ADDED, "MB-MCAP", "reviewer", {"note": "Replayed note."}, "note:1")
    first = rig.rt.record(rig.run_id, "asha", [event], token="G1-7-abc")
    again = rig.rt.record(rig.run_id, "asha", [event], token="G1-7-abc")
    other = rig.rt.record(rig.run_id, "asha", [event], token="G1-8-abc")
    assert len(first) == 1 and again == [] and len(other) == 1
    assert rig.ledger.verify().ok
