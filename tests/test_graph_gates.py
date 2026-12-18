"""Gates G0 and G1 of the run graph, on the synthetic Demo Optics pack: what each gate asks, what it refuses, and what it
leaves in the saved state and in the audit trail."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from graph_fixtures import (
    ASHA,
    BEN,
    MEERA,
    OMAR,
    RAVI,
    ZOE,
    Rigs,
    build_rig,
    complete,
    entries,
    fork,
    g0_command,
    refuse,
    settle,
    to_g0,
    to_g1,
)
from langgraph.types import Command
from test_pipeline import demo_documents

from ipo_note.audit.ledger import AuditAction
from ipo_note.config.loader import load_profile
from ipo_note.graph.actors import Actor, Role
from ipo_note.graph.engine import NotAllowed, NotWaiting, RunStatus, UnknownRun
from ipo_note.graph.gates import CommandRejected
from ipo_note.policy.engine import readings_to_adopt
from ipo_note.records import BuildClass, DocType
from ipo_note.settings import load_settings


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


@pytest.fixture(scope="module")
def built(tmp_path_factory, profile):
    base = tmp_path_factory.mktemp("gates")
    out = {}
    for name, step in (("g0", to_g0), ("g1", to_g1), ("g1_settled", lambda r: settle(r, to_g1(r)))):
        rig = build_rig(base / name, profile)
        step(rig)
        rig.close()
        out[name] = base / name
    return out


@pytest.fixture
def rigs(built, tmp_path, profile):
    pool = Rigs(tmp_path, profile, built)
    yield pool
    pool.close()


@pytest.fixture
def forked(rigs):
    return rigs.copy


@pytest.fixture
def fresh(rigs):
    return rigs.fresh


def g1_cmd(st: RunStatus, kind: str, **kw: Any) -> dict[str, Any]:
    return {"kind": kind, "token": st.token, **kw}


def first(rig: Any, severity: str, *, options: bool | None = None) -> Any:
    result = rig.rt.result(rig.values())
    return next(e for e in result.exceptions if e.severity == severity and e.status.value == "open"
                and (options is None or bool(e.options) is options))


# ------------------------------------------------------------------------------------------------- G0


def test_a_run_waits_at_g0_before_a_single_field_is_read(fresh):
    rig = fresh()
    st = to_g0(rig)
    assert (st.status, st.stage, st.gate, st.actions) == ("awaiting", "G0", "G0", ("g0.confirm",))
    assert st.awaiting_roles == ("reviewer",) and st.started_by == "asha" and st.version == 0
    assert rig.calls == {"ingest": 1, "extract": 0, "render": 0}  # nothing is extracted before the class is confirmed
    assert [e.subject for e in entries(rig, AuditAction.DOCUMENT_INGESTED)] == [
        "NSE-1", "RHP-1", "ANCHOR-1", "MYSTERY-1"]
    created = entries(rig, AuditAction.RUN_CREATED)[0]
    assert created.run == st.run_id and created.actor == "asha" and created.detail["documents"] == 4
    assert [(s.run_id, s.status, s.stage) for s in rig.engine.runs()] == [(st.run_id, "awaiting", "G0")]
    assert "4 document(s) registered; 4 await a decision at gate G0" in st.timeline[-1]["text"]


def test_g0_shows_the_policy_the_rules_the_bank_parameters_and_each_document(forked, profile):
    rig = forked("g0")
    view = rig.engine.view(rig.run_id)
    json.dumps(view)  # all of it is plain data
    assert view["token"] == rig.status().token
    assert view["policy"]["version"] == "DEMO-2026.1" and view["policy"]["confirm_sha256"] == profile.policy_checksum
    assert view["policy"]["synthetic"] is True and view["policy"]["source_sha256"] is None
    assert view["policy"]["version_to_enter"] is False
    assert [r["test_id"] for r in view["readings"]] == [c.test_id for c in readings_to_adopt(profile.policy)]
    assert all(r["proposed"] == r["options"][0]["definition"] for r in view["readings"])
    bank = view["bank_params"]
    assert bank["as_of"] == "2026-09-30" and bank["age_days"] == 14 and bank["stale"] is False
    assert bank["sha256"] == profile.files["bank_params"].sha256
    assert view["flagged"] == ["ANCHOR-1", "MYSTERY-1", "NSE-1", "RHP-1"]
    assert view["model_use"] == {"mode": "off", "classes_that_may_reach_a_model": ["public"]}
    assert not any(d["reaches_a_model"] for d in view["documents"])
    assert "unknown" not in {t["doc_type"] for t in view["allowed_types"]}


def test_only_a_reviewer_can_answer_g0(forked):
    rig = forked("g0")
    st = rig.status()
    for who in (RAVI, MEERA, OMAR, ZOE):
        refuse(rig, g0_command(rig, st), who, "needs the role reviewer")


def test_an_answer_to_a_screen_that_has_moved_on_is_refused(forked):
    rig = forked("g0")
    st = rig.status()
    refuse(rig, g0_command(rig, st, token="G0-0-ffffffffffffffff"), match="screen that has since changed")
    refuse(rig, g1_cmd(st, "g1.complete", confirm=True), match="not waiting for that")
    refuse(rig, {"kind": "g0.confirm", "token": st.token}, match="policy")  # missing parts are named, not guessed


def test_the_checksums_confirmed_must_be_the_ones_that_were_shown(forked, profile):
    rig = forked("g0")
    st = rig.status()
    other = g0_command(rig, st)
    other["policy"] = {**other["policy"], "source_sha256": "c" * 64}
    refuse(rig, other, match="is not the one the policy shows")
    refuse(rig, g0_command(rig, st, bank_params_sha256="d" * 64), match="bank parameters are not the ones")
    older = g0_command(rig, st)
    older["policy"] = {**older["policy"], "version": "DEMO-2025.4"}
    refuse(rig, older, match="transcribed from version DEMO-2026.1, not DEMO-2025.4")


def test_every_document_needs_a_decision_unless_the_reviewer_confirms_the_rest(forked):
    rig = forked("g0")
    st = rig.status()
    refuse(rig, g0_command(rig, st, confirm_remaining_documents=False), match="3 document.s. still need a decision")
    refuse(rig, g0_command(rig, st, documents=[{"doc_id": "NOPE-9", "decision": "confirm"}]), match="No such document")
    twice = [{"doc_id": "NSE-1", "decision": "confirm"}, {"doc_id": "NSE-1", "decision": "confirm"}]
    refuse(rig, g0_command(rig, st, documents=twice), match="answered twice")


def test_an_unknown_document_is_never_confirmed_as_it_is(forked):
    rig = forked("g0")
    st = rig.status()
    refuse(rig, g0_command(rig, st, documents=[{"doc_id": "MYSTERY-1", "decision": "confirm"}]),
           match="say what it is, or leave it out")


def test_a_reviewer_can_say_what_a_document_really_is(forked):
    rig = forked("g0")
    st = rig.status()
    answer = {"doc_id": "MYSTERY-1", "decision": "reclassify", "doc_type": "market_data_links",
              "reason": "It is the list of market-data pages the desk uses."}
    st = rig.engine.answer(st.run_id, g0_command(rig, st, documents=[answer]), ASHA)
    assert st.stage == "G1"
    records = {r.doc_id: r for r in rig.rt.records(rig.values())}
    changed = records["MYSTERY-1"]
    assert changed.doc_type is DocType.MARKET_LINKS and changed.build_class is BuildClass.PUBLIC
    assert changed.confirmed_by == "asha" and changed.confirmed_at == rig.clock.now and not changed.needs_confirmation
    assert "reclassified from unknown by asha" in changed.classification_basis[-1]
    assert rig.seen[-1] == ["ANCHOR-1", "MYSTERY-1", "NSE-1", "RHP-1"]
    event = next(e for e in entries(rig, AuditAction.DOCUMENT_CLASSIFIED) if e.subject == "MYSTERY-1")
    assert event.detail["decision"] == "reclassified" and event.detail["to_type"] == "market_data_links"
    assert event.detail["from_class"] == "unknown" and event.detail["to_class"] == "public"


def test_a_document_left_out_is_never_read_and_the_trail_says_so(forked):
    rig = forked("g0")
    st = rig.engine.answer(rig.run_id, g0_command(rig, rig.status()), ASHA)
    assert st.stage == "G1" and rig.calls["extract"] == 1
    assert rig.seen == [["ANCHOR-1", "NSE-1", "RHP-1"]]  # the one left out never reaches the parsers
    assert "MYSTERY-1" not in {r.doc_id for r in rig.rt.records(rig.values())}
    left_out = next(e for e in entries(rig, AuditAction.DOCUMENT_CLASSIFIED) if e.subject == "MYSTERY-1")
    assert left_out.detail["decision"] == "left out" and left_out.detail["to_type"] is None
    others = [e for e in entries(rig, AuditAction.DOCUMENT_CLASSIFIED) if e.subject != "MYSTERY-1"]
    assert {e.detail["decision"] for e in others} == {"confirmed with the rest"} and len(others) == 3
    assert all(e.actor == "asha" and e.run == st.run_id for e in entries(rig, AuditAction.DOCUMENT_CLASSIFIED))


def test_g0_records_the_policy_confirmation_with_the_actor_and_the_servers_clock(forked, profile):
    rig = forked("g0")
    rig.clock.advance(hours=2)
    choice = readings_to_adopt(profile.policy)[0]
    cmd = g0_command(rig, rig.status())
    cmd["policy"] = {**cmd["policy"], "effective_date": "2026-04-01", "note": "Version read from page 1.",
                     "readings": {choice.test_id: choice.proposed}}
    rig.engine.answer(rig.run_id, cmd, ASHA)
    confirmation = rig.values()["run_state"]["confirmation"]
    assert confirmation["confirmed_by"] == "asha" and confirmation["confirmed_at"].startswith("2026-10-14T14:00:00")
    assert confirmation["readings"] == {choice.test_id: choice.proposed}
    confirmed = entries(rig, AuditAction.POLICY_CONFIRMED)[0]
    assert confirmed.actor == "asha" and confirmed.detail["version"] == "DEMO-2026.1" and confirmed.detail["readings"] == 1
    assert confirmed.detail["bank_params_sha256"] == rig.profile.files["bank_params"].sha256
    adopted = entries(rig, AuditAction.READING_ADOPTED)[0]
    assert adopted.subject == choice.test_id and adopted.detail["reading"] == choice.proposed
    done = [e for e in entries(rig, AuditAction.GATE_COMPLETED) if e.subject == "G0"][0]
    assert done.detail["documents_left_out"] == 1 and done.detail["readings_adopted"] == 1


def test_a_reading_the_rule_does_not_have_is_refused_up_front(forked):
    rig = forked("g0")
    choice = readings_to_adopt(rig.profile.policy)[0]
    for readings, match in (({choice.test_id: "not a reading"}, "not one of its readings"),
                            ({"MB-NOPE": "x"}, "not a rule with alternative readings")):
        cmd = g0_command(rig, rig.status())
        cmd["policy"] = {**cmd["policy"], "readings": readings}
        refuse(rig, cmd, match=match)


def test_a_step_that_fails_leaves_the_run_where_it_was_and_resume_carries_on(fresh):
    rig = fresh(failures={"extract": 1})
    st = to_g0(rig)
    st = rig.engine.answer(st.run_id, g0_command(rig, st), ASHA)
    assert st.status == "failed" and "disk is full" in (st.error or "") and st.stage == "extract"
    failed = entries(rig, AuditAction.RUN_FAILED)
    assert len(failed) == 1 and failed[0].subject == "extract" and "disk is full" in failed[0].detail["error"]
    with pytest.raises(NotWaiting, match="failed"):
        rig.engine.answer(st.run_id, g0_command(rig, st), ASHA)
    with pytest.raises(NotAllowed):
        rig.engine.resume(st.run_id, ZOE)
    st = rig.engine.resume(st.run_id, ASHA)
    assert (st.status, st.stage) == ("awaiting", "G1") and rig.calls["extract"] == 2 and rig.calls["ingest"] == 1
    assert len(entries(rig, AuditAction.POLICY_CONFIRMED)) == 1  # G0 was not asked, or recorded, again
    with pytest.raises(NotWaiting, match="nothing to resume"):
        rig.engine.resume(st.run_id, ASHA)


# ------------------------------------------------------------------------------------------------- G1


def test_g1_shows_the_findings_the_rules_left_to_judgement_and_what_blocks_completion(forked):
    rig = forked("g1")
    view = rig.engine.view(rig.run_id)
    json.dumps(view)
    assert view["gate"] == "G1" and view["version"] == 1 and view["can_complete"] is False
    assert len(view["complete_blockers"]) == view["summary"]["by_severity"]["open_critical"] == 12
    assert {d["test_id"] for d in view["decisions_needed"]} >= {"MB-LEGAL", "MB-DEFAULT", "MB-CONFLICT"}
    assert view["compliance"]["outcome"] == "not_eligible_as_proposed" and view["board"] == "mainboard"
    assert view["reviewer"]["application_amount"] is None and view["anchor_unclassified"] == []
    assert {e["severity"] for e in view["exceptions"]} == {"critical", "major", "minor", "info"}


def test_a_reviewer_resolves_a_finding_and_the_trail_names_the_reviewer(forked):
    rig = forked("g1")
    rig.clock.advance(minutes=30)
    st = rig.status()
    e = first(rig, "critical", options=False)
    cmd = g1_cmd(st, "g1.resolve", exception_id=e.exception_id, fingerprint=e.fingerprint, resolution="accepted",
                 rationale="Checked the offer document; the gap is stated and accepted.")
    after = rig.engine.answer(st.run_id, cmd, ASHA)
    res = rig.values()["run_state"]["resolutions"][0]
    assert res["resolved_by"] == "asha" and res["resolved_at"].startswith("2026-10-14T12:30")  # the server's clock
    assert rig.values()["makers"] == ["asha"] and after.token != st.token
    assert rig.rt.result(rig.values()).exception_summary.by_severity["open_critical"] == 11
    event = entries(rig, AuditAction.EXCEPTION_RESOLVED)[0]
    assert event.subject == e.exception_id and event.actor == "asha" and event.run == st.run_id
    assert event.detail["kind"] == "accepted" and event.detail["severity"] == "critical"
    assert event.detail["finding_fingerprint"] == e.fingerprint[:16]
    assert after.timeline[-1]["actor"] == "asha" and "resolved" in after.timeline[-1]["text"]


def test_a_resolution_is_refused_when_the_finding_changed_does_not_exist_or_cannot_take_it(forked):
    rig = forked("g1")
    st = rig.status()
    e = first(rig, "critical", options=False)
    base = dict(exception_id=e.exception_id, fingerprint=e.fingerprint, resolution="accepted",
                rationale="Checked and accepted for the test.")
    refuse(rig, g1_cmd(st, "g1.resolve", **{**base, "fingerprint": "e" * 64}), match="has changed since it was opened")
    refuse(rig, g1_cmd(st, "g1.resolve", **{**base, "exception_id": "EXC-XXX-00000000"}), match="no such finding")
    refuse(rig, g1_cmd(st, "g1.resolve", **{**base, "resolution": "acknowledged"}), match="only information items")
    refuse(rig, g1_cmd(st, "g1.resolve", **{**base, "rationale": "short"}), match="rationale")
    refuse(rig, g1_cmd(st, "g1.resolve", **{**base, "resolution": "selected_value"}), match="needs the value")
    refuse(rig, g1_cmd(st, "g1.resolve", **base), BEN.model_copy(update={"roles": (Role.CHECKER,)}),
           match="needs the role preparer or reviewer")


def test_information_items_are_acknowledged_together_and_nothing_else_is(forked):
    rig = forked("g1")
    st = rig.status()
    info = [e for e in rig.rt.result(rig.values()).exceptions if e.severity == "info"]
    assert len(info) >= 2
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.acknowledge_info", rationale="Information noted by the desk."), ASHA)
    result = rig.rt.result(rig.values())
    assert not [e for e in result.exceptions if e.severity == "info" and e.status.value == "open"]
    assert result.exception_summary.by_severity["open_critical"] == 12  # no critical finding was swept up
    resolved = entries(rig, AuditAction.EXCEPTION_RESOLVED)
    assert len(resolved) == len(info) and {e.detail["kind"] for e in resolved} == {"acknowledged"}
    refuse(rig, g1_cmd(st, "g1.acknowledge_info", rationale="Information noted again."),
           match="no open information items")


def test_a_rule_left_to_judgement_takes_a_decision_and_only_such_a_rule(forked):
    rig = forked("g1")
    st = rig.status()
    refuse(rig, g1_cmd(st, "g1.decide", test_id="MB-NOPE", status="compliant", rationale="Checked it myself."),
           match="unknown tests")
    refuse(rig, g1_cmd(st, "g1.decide", test_id="MB-MCAP", status="compliant", rationale="Checked it myself."),
           match="concluded by the engine")
    refuse(rig, g1_cmd(st, "g1.decide", test_id="MB-LEGAL", status="conditional", rationale="Checked it myself."),
           match="concludes compliant, breached or not applicable")
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.decide", test_id="MB-LEGAL", status="compliant",
                                             rationale="Counsel confirmed there is no restriction.",
                                             evidence=["legal opinion of 12 October"]), ASHA)
    test = rig.rt.result(rig.values()).compliance.get("MB-LEGAL")
    assert test.status.value == "compliant" and test.decision is not None and test.decision.decided_by == "asha"
    event = entries(rig, AuditAction.DECISION_RECORDED)[0]
    assert event.subject == "MB-LEGAL" and event.detail["evidence"] == "legal opinion of 12 October"
    view = rig.engine.view(st.run_id)
    assert "MB-LEGAL" not in {d["test_id"] for d in view["decisions_needed"]}


def test_a_note_never_changes_a_status(forked):
    rig = forked("g1")
    st = rig.status()
    before = rig.rt.result(rig.values()).compliance.get("MB-MCAP").status
    refuse(rig, g1_cmd(st, "g1.note", test_id="MB-NOPE", note="A note on nothing."), match="unknown tests")
    rig.engine.answer(st.run_id, g1_cmd(st, "g1.note", test_id="MB-MCAP", note="Valuation page to be re-read."), ASHA)
    test = rig.rt.result(rig.values()).compliance.get("MB-MCAP")
    assert test.status is before and "Valuation page to be re-read." in test.reviewer_note
    assert entries(rig, AuditAction.NOTE_ADDED)[0].detail["note"] == "Valuation page to be re-read."


def test_entering_the_application_changes_the_working_and_the_trail_keeps_old_and_new(forked):
    rig = forked("g1")
    st = rig.status()
    cmd = g1_cmd(st, "g1.inputs", reason="Treasury sized the application at Rs 99.5 crore.",
                 changes={"application_amount": "995000000", "issuer_industry": "Defence electronics"})
    after = rig.engine.answer(st.run_id, cmd, ASHA)
    assert after.fingerprint != st.fingerprint
    result = rig.rt.result(rig.values())
    assert result.calc.value("allotment.application_amount#standard") is not None
    event = entries(rig, AuditAction.INPUT_ENTERED)[0]
    assert event.detail["application_amount"] == "empty -> 995000000"
    assert event.detail["issuer_industry"] == "empty -> Defence electronics" and "Rs 99.5 crore" in event.detail["reason"]
    refuse(rig, g1_cmd(after, "g1.inputs", reason="Entering the very same figure again.",
                       changes={"application_amount": "995000000"}), match="Nothing would change")


def test_an_entry_left_out_of_a_change_keeps_its_value_through_the_saved_answer(forked):
    """The answer is saved and read back by the graph; whatever a change does not name must survive that trip."""
    rig = forked("g1")
    st = rig.status()
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.inputs", reason="Desk rates, blocking period and premium entered.",
                                             changes={"treps_rate_pct": "6.40", "fd_rate_pct": "7.00",
                                                      "days_blocked": "6", "gmp": "12.5"}), ASHA)
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.inputs", reason="Treasury sized the application at Rs 75 crore.",
                                             changes={"application_amount": "750000000"}), ASHA)
    kept = rig.values()["reviewer"]
    assert (kept["treps_rate_pct"], kept["fd_rate_pct"], kept["days_blocked"], kept["gmp"]) == ("6.40", "7.00", "6", "12.5")
    assert kept["application_amount"] == "750000000"
    assert set(entries(rig, AuditAction.INPUT_ENTERED)[-1].detail) == {"application_amount", "reason"}
    snap = {"gmp": {"source_url": "https://example.org/gmp", "retrieved_at": "2026-10-14T11:30:00+05:30"}}
    rig.engine.answer(st.run_id, g1_cmd(st, "g1.inputs", reason="Source and time of the premium recorded.",
                                        snapshots=snap), ASHA)
    assert rig.values()["reviewer"]["gmp"] == "12.5"  # a source recorded alone changes no entry


def test_a_market_value_needs_its_source_and_time_and_cannot_be_dated_in_the_future(forked):
    rig = forked("g1")
    st = rig.status()
    stale = {"undated_entry"}

    def undated() -> set[str]:
        return {e.code for e in rig.rt.result(rig.values()).exceptions} & stale

    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.inputs", reason="Read the grey-market premium off the page.",
                                             changes={"gmp": "12.5"}), ASHA)
    assert undated() == stale  # a premium with no source and time is itself a finding
    when = "2026-10-14T11:30:00+05:30"
    snap = {"gmp": {"source_url": "https://example.org/gmp", "retrieved_at": when}}
    refuse(rig, g1_cmd(st, "g1.inputs", reason="Dated tomorrow by mistake here.",
                       snapshots={"gmp": {**snap["gmp"], "retrieved_at": "2026-10-15T11:30:00+05:30"}}),
           match="dated in the future")
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.inputs", reason="Source and time of the premium recorded.",
                                             snapshots=snap), ASHA)
    assert undated() == set()
    stored = rig.values()["snapshots"]["gmp"]
    assert stored["entered_by"] == "asha" and stored["source_url"] == "https://example.org/gmp"
    event = [e for e in entries(rig, AuditAction.INPUT_ENTERED)][-1]
    assert event.detail["gmp_source"] == "https://example.org/gmp" and event.detail["gmp_read_at"] == when


def test_when_the_documents_do_not_say_the_board_only_that_can_be_answered(fresh):
    def no_board():
        docs = demo_documents()
        for d in docs:
            if d.doc_type is DocType.NSE_ISSUE_INFO:
                d.records.pop("issue.board")  # type: ignore[attr-defined]
        return docs

    rig = fresh(documents=no_board)
    st = to_g0(rig)
    st = rig.engine.answer(st.run_id, g0_command(rig, st), ASHA)
    assert st.stage == "G1" and st.blocked and "choose the board" in st.blocked and st.actions == ("g1.inputs",)
    view = rig.engine.view(st.run_id)
    assert view["blocked"] and view["can_complete"] is False and view["exceptions"] == []
    refuse(rig, g1_cmd(st, "g1.complete", confirm=True), match="not waiting for that")
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.inputs", reason="The cover page says main board.",
                                             board="mainboard"), ASHA)
    assert st.blocked is None and set(st.actions) >= {"g1.resolve", "g1.complete"} and st.fingerprint
    assert rig.values()["board"] == "mainboard"
    assert entries(rig, AuditAction.INPUT_ENTERED)[0].detail["board"] == "not stated -> mainboard"


def test_the_review_cannot_be_completed_while_a_critical_finding_is_open(forked):
    rig = forked("g1")
    st = rig.status()
    after = refuse(rig, g1_cmd(st, "g1.complete", confirm=True, note="Nothing else to say about this."),
                   match=r"12 critical finding\(s\) are still open")
    assert after.stage == "G1" and rig.status().version == 0


def test_major_findings_may_stay_open_only_with_a_reason(forked):
    rig = forked("g1_settled")
    st = rig.status()
    assert st.stage == "G1" and rig.rt.result(rig.values()).exception_summary.by_severity["open_major"] > 0
    refuse(rig, g1_cmd(st, "g1.complete", confirm=True), match=r"major finding\(s\) are still open")
    refuse(rig, g1_cmd(st, "g1.complete", confirm=True, note="short"), match=r"major finding\(s\) are still open")
    st = complete(rig, st)
    assert (st.status, st.stage, st.step, st.version) == ("awaiting", "G2", "submit", 1)
    done = [e for e in entries(rig, AuditAction.GATE_COMPLETED) if e.subject == "G1"][0]
    assert done.detail["open_major"] > 0 and "checker's attention" in done.detail["note"] and done.actor == "asha"
    assert done.detail["findings_open"] > 0 and done.detail["policy_outcome"] == "not_eligible_as_proposed"


def test_the_people_who_decided_are_recorded_as_makers(forked):
    rig = forked("g1")
    st = rig.status()
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.note", test_id="MB-MCAP", note="Valuation page re-read."), BEN)
    st = rig.engine.answer(st.run_id, g1_cmd(st, "g1.note", test_id="MB-LEGAL", note="Counsel asked."), ASHA)
    assert rig.values()["makers"] == ["asha", "ben"]


def test_a_refusal_that_reaches_the_node_is_recorded_and_the_gate_asks_again(forked):
    """LangGraph keeps a resumed value as a pending write: a node that raised on it would be stuck on it for good."""
    rig = forked("g1")
    st = rig.status()
    bad = {"actor": ASHA.model_dump(mode="json"), "at": rig.clock.now.isoformat(),
           "command": g1_cmd(st, "g1.decide", test_id="MB-NOPE", status="compliant",
                             rationale="Slipped past the engine's own check somehow.")}
    rig.engine.graph.invoke(Command(resume=bad), rig.engine._config(st.run_id))  # not through engine.answer
    after = rig.status()
    assert after.status == "awaiting" and after.stage == "G1" and after.error is None
    assert "unknown tests" in after.rejection["message"] and after.rejection["by"] == "asha"
    assert after.token != st.token  # a fresh prompt, so the screen shows the refusal and asks again
    e = first(rig, "critical", options=False)
    ok = g1_cmd(after, "g1.resolve", exception_id=e.exception_id, fingerprint=e.fingerprint, resolution="accepted",
                rationale="A good answer is taken after the refused one.")
    assert rig.engine.answer(st.run_id, ok, ASHA).rejection is None


def test_two_people_answering_the_same_prompt_at_once_give_one_answer(forked):
    rig = forked("g1")
    st = rig.status()
    e = first(rig, "critical", options=False)
    cmd = g1_cmd(st, "g1.resolve", exception_id=e.exception_id, fingerprint=e.fingerprint, resolution="accepted",
                 rationale="Both reviewers clicked at the same moment.")
    barrier = threading.Barrier(2)

    def go(actor: Actor) -> str:
        barrier.wait()
        try:
            rig.engine.answer(st.run_id, cmd, actor)
            return "accepted"
        except CommandRejected as exc:
            return f"refused: {exc}"

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(go, [ASHA, BEN]))
    assert results[0] == "accepted" and "screen that has since changed" in results[1]
    assert len(rig.values()["run_state"]["resolutions"]) == 1 and len(entries(rig, AuditAction.EXCEPTION_RESOLVED)) == 1


def test_a_run_that_does_not_exist_or_is_not_waiting_says_so(forked):
    rig = forked("g1")
    with pytest.raises(UnknownRun):
        rig.engine.status("RUN-00000000-00000000")
    with pytest.raises(UnknownRun):
        rig.engine.answer("RUN-00000000-00000000", {}, ASHA)
    assert rig.engine.view(rig.run_id)["gate"] == "G1"


def test_starting_a_run_needs_the_right_role_and_a_real_folder(fresh, tmp_path):
    rig = fresh()
    with pytest.raises(NotAllowed, match="cannot start a run"):
        rig.engine.start(rig.pack, RAVI)
    with pytest.raises(FileNotFoundError):
        rig.engine.start(tmp_path / "no-such-folder", ASHA)
    with pytest.raises(ValueError, match="mainboard or sme"):
        rig.engine.start(rig.pack, ASHA, board="neither")
    assert rig.engine.runs() == []
    st = rig.engine.start(rig.pack, OMAR)  # an operator may
    assert st.started_by == "omar"


def test_two_runs_are_independent_and_listed_newest_first(fresh):
    rig = fresh()
    one = to_g0(rig)
    rig.clock.advance(hours=1)
    two = rig.engine.start(rig.pack, ASHA)
    assert one.run_id != two.run_id
    rig.engine.answer(two.run_id, g0_command(rig, two), ASHA)
    assert [(r.run_id, r.stage) for r in rig.engine.runs()] == [(two.run_id, "G1"), (one.run_id, "G0")]
    assert rig.engine.status(one.run_id).stage == "G0"  # the other run's answer did not touch this one


def test_a_run_saved_to_disk_carries_on_in_a_new_process(forked, built, profile, tmp_path):
    rig = forked("g1")
    st = rig.status()
    rig.close()
    reopened = fork(built["g1"], tmp_path / "again", profile)
    try:
        again = reopened.status()
        assert (again.stage, again.token, again.fingerprint) == (st.stage, st.token, st.fingerprint)
        assert reopened.calls == {"ingest": 0, "extract": 0, "render": 0}  # nothing is repeated
        e = first(reopened, "critical", options=False)
        cmd = g1_cmd(again, "g1.resolve", exception_id=e.exception_id, fingerprint=e.fingerprint,
                     resolution="accepted", rationale="Carried on after the process was restarted.")
        assert reopened.engine.answer(again.run_id, cmd, ASHA).stage == "G1"
        assert reopened.calls["ingest"] == 0
    finally:
        reopened.close()


def test_the_checkpoints_show_what_the_run_looked_like_after_each_step(forked):
    rig = forked("g1")
    history = rig.engine.history(rig.run_id)
    assert [h["step"] for h in history] == sorted(h["step"] for h in history) and len(history) >= 6
    assert len({h["checkpoint_id"] for h in history}) == len(history)
    assert history[-1]["next"] == ["g1"]


def test_the_same_documents_and_decisions_give_the_same_result_twice(fresh):
    fingerprints = []
    for _ in range(2):
        rig = fresh()
        fingerprints.append(to_g1(rig).fingerprint)
    assert fingerprints[0] == fingerprints[1] and fingerprints[0]


def test_g1_settled_run_has_nothing_left_that_blocks(forked):
    rig = forked("g1_settled")
    view = rig.engine.view(rig.run_id)
    assert view["can_complete"] and view["needs_note"] and view["summary"]["can_approve"] is True
    assert isinstance(view["summary"]["blocking"], list) and view["summary"]["blocking"] == []


def test_a_gate_opened_before_the_profile_changed_takes_an_answer_to_the_current_screen(forked, monkeypatch):
    """Refreshed bank figures or a new policy file while a run waits at G1 must not leave it unanswerable."""
    rig = forked("g1")
    before = rig.status()
    monkeypatch.setattr(type(rig.rt.profile), "fingerprint", property(lambda self: "f" * 64))
    now = rig.status()
    assert now.token != before.token and rig.engine.view(now.run_id)["token"] == now.token
    refuse(rig, g1_cmd(before, "g1.decide", test_id="MB-LEGAL", status="compliant",
                       rationale="Counsel confirmed there is no restriction."), match="screen that has since changed")
    rig.engine.answer(now.run_id, g1_cmd(now, "g1.decide", test_id="MB-LEGAL", status="compliant",
                                         rationale="Counsel confirmed there is no restriction."), ASHA)
    assert rig.rt.result(rig.values()).compliance.get("MB-LEGAL").status.value == "compliant"
