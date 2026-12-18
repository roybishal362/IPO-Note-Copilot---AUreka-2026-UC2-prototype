"""The audit trail: every way of altering it is caught, and the ordinary ways of using it work."""

from __future__ import annotations

import csv
import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from calc_fixtures import CR
from test_pipeline import demo_documents, request

from ipo_note.audit.events import record_run, record_state
from ipo_note.audit.ledger import (
    GENESIS, AuditAction, Ledger, LedgerError, file_digest, load_key,
)
from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.pipeline import RunState, assemble
from ipo_note.records import (
    IST, ComplianceStatus, PolicyConfirmation, Resolution, ResolutionKind, ReviewerDecision,
)
from ipo_note.settings import SettingsError, load_settings

KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))


class Clock:
    """A clock that moves one second each time it is read, so entries are ordered and tests are repeatable."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 16, 10, 0, 0, tzinfo=IST)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def make(tmp_path: Path, key: bytes | None = KEY) -> Ledger:
    return Ledger(tmp_path / "audit.jsonl", key, clock=Clock())


def add(ledger: Ledger, n: int = 1, **kw):
    out = []
    for i in range(n):
        out.append(ledger.append(actor=kw.get("actor", "Asha Rao"), action=kw.get("action", AuditAction.NOTE_ADDED),
                                 subject=kw.get("subject", f"MB-RATING-{i}"), detail=kw.get("detail", {"note": f"n{i}"})))
    return out


def lines(ledger: Ledger) -> list[dict]:
    return [json.loads(x) for x in ledger.path.read_text(encoding="utf-8").splitlines()]


def rewrite(ledger: Ledger, rows: list[dict]) -> None:
    ledger.path.write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"
                                   for r in rows), encoding="utf-8")


# --------------------------------------------------------------------------------------- ordinary use


def test_an_empty_trail_is_intact(tmp_path):
    report = make(tmp_path).verify()
    assert report.entries == 0 and report.ok and report.head is None


def test_entries_are_numbered_chained_and_signed(tmp_path):
    ledger = make(tmp_path)
    first, second, third = add(ledger, 3)
    assert (first.seq, second.seq, third.seq) == (1, 2, 3)
    assert first.prev_hash == GENESIS and second.prev_hash == first.hash and third.prev_hash == second.hash
    report = ledger.verify()
    assert report.ok and report.entries == 3 and report.head == third.hash
    assert "3 entries, chain and signatures verified" in report.describe()


def test_the_same_input_in_a_different_order_of_keys_gives_the_same_hash(tmp_path):
    a, b = make(tmp_path / "a"), make(tmp_path / "b")
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    a = make(tmp_path / "a")
    b = make(tmp_path / "b")
    ea = a.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X", detail={"one": 1, "two": 2})
    eb = b.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X", detail={"two": 2, "one": 1})
    assert ea.hash == eb.hash and ea.mac == eb.mac


def test_rupee_signs_and_indian_scripts_survive_and_hash_stably(tmp_path):
    ledger = make(tmp_path)
    ledger.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="MB-LEGAL",
                  detail={"note": "₹595 crore · निवेश समिति"})
    assert "₹595 crore" in ledger.path.read_text(encoding="utf-8")
    assert ledger.verify().ok and ledger.entries()[0].detail["note"] == "₹595 crore · निवेश समिति"


def test_entries_are_read_back_as_written(tmp_path):
    ledger = make(tmp_path)
    ledger.append(actor="Asha Rao", role="gate G1", action=AuditAction.EXCEPTION_RESOLVED, subject="EXC-CON-1",
                  run="a" * 64, detail={"kind": "selected_value", "ok": True, "count": 3, "none": None})
    (entry,) = ledger.entries()
    assert entry.role == "gate G1" and entry.run == "a" * 64
    assert entry.detail == {"kind": "selected_value", "ok": True, "count": 3, "none": None}
    assert entry.at.utcoffset() == timedelta(hours=5, minutes=30)


# ------------------------------------------------------------------------------------- what is refused


def test_detail_must_be_flat_and_short(tmp_path):
    ledger = make(tmp_path)
    for bad in ({"Key": "x"}, {"nested": {"a": 1}}, {"list": [1]}, {"long": "x" * 2001}, {"1st": "x"}):
        with pytest.raises(LedgerError):
            ledger.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X", detail=bad)
    with pytest.raises(LedgerError):
        ledger.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X",
                      detail={f"k{i}": i for i in range(31)})
    assert ledger.verify().entries == 0  # nothing half-written


def test_personal_data_in_a_detail_is_masked_before_it_is_written(tmp_path):
    ledger = make(tmp_path)
    ledger.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X",
                  detail={"note": "call +91 98765 43210 or write to someone@example.org; PAN ABCPE1234F"})
    text = ledger.path.read_text(encoding="utf-8")
    assert "98765" not in text and "someone@example.org" not in text and "ABCPE1234F" not in text
    assert "[phone]" in text and "[email]" in text and "[pan]" in text


def test_actor_and_subject_must_be_single_lines(tmp_path):
    ledger = make(tmp_path)
    with pytest.raises(Exception):
        ledger.append(actor="Asha\nRao", action=AuditAction.NOTE_ADDED, subject="X")
    with pytest.raises(Exception):
        ledger.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X\r\nY")
    with pytest.raises(Exception):
        ledger.append(actor="A", action=AuditAction.NOTE_ADDED, subject="X")  # too short to name anyone
    assert ledger.verify().entries == 0


def test_without_a_key_nothing_can_be_written_and_verification_says_it_could_not_check_signatures(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 2)
    keyless = Ledger(ledger.path, None, clock=Clock())
    with pytest.raises(LedgerError, match="no signing key"):
        keyless.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X")
    report = keyless.verify()
    assert report.intact and not report.authenticated and not report.ok
    assert "NOT checked" in report.describe()


# -------------------------------------------------------------------------------------- tamper evidence


def test_a_changed_entry_is_named(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 4)
    rows = lines(ledger)
    rows[1]["actor"] = "Someone Else"
    rewrite(ledger, rows)
    report = ledger.verify()
    assert not report.ok
    assert report.status[2] == "hash_mismatch" and report.status[1] == "ok" and report.status[3] == "ok"
    assert "entry 2 was changed" in report.describe()


def test_a_forger_who_recomputes_the_chain_without_the_key_is_caught_by_the_signatures(tmp_path):
    from ipo_note.audit import ledger as mod

    ledger = make(tmp_path)
    add(ledger, 3)
    rows = lines(ledger)
    rows[1]["subject"] = "FORGED"
    prev = GENESIS
    for row in rows:  # recompute every hash so the chain is internally perfect
        row["prev_hash"] = prev
        row["hash"] = prev = mod._digest(row["prev_hash"], row)
    rewrite(ledger, rows)
    report = ledger.verify()
    assert not report.ok
    kinds = {p.kind for p in report.problems}
    assert "mac_invalid" in kinds and "hash_mismatch" not in kinds and "chain_broken" not in kinds
    assert report.status[1] == "ok"  # nothing in the first entry changed, so its signature still holds
    assert report.status[2] == report.status[3] == "mac_invalid"
    # the anchor (also signed) no longer matches the rewritten end of the log either
    assert "anchor_mismatch" in kinds


def test_a_removed_middle_entry_is_caught(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 4)
    rows = lines(ledger)
    del rows[1]
    rewrite(ledger, rows)
    report = ledger.verify()
    assert not report.ok and report.status[2] in ("bad_seq", "chain_broken")
    assert {p.kind for p in report.problems} >= {"bad_seq", "chain_broken", "truncated"}


def test_an_inserted_entry_is_caught(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    rows = lines(ledger)
    rows.insert(1, dict(rows[0]))
    rewrite(ledger, rows)
    assert not ledger.verify().ok


def test_entries_removed_from_the_end_leave_a_clean_chain_so_only_the_anchor_shows_it(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 5)
    rows = lines(ledger)[:3]
    rewrite(ledger, rows)
    report = ledger.verify()
    assert not report.ok
    assert [p.kind for p in report.problems] == ["truncated"]
    assert "2 entries removed from the end" in report.describe()


def test_deleting_the_anchor_does_not_hide_anything(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    ledger.anchor_path.unlink()
    report = ledger.verify()
    assert not report.ok and report.problems[0].kind == "anchor_missing"


def test_a_forged_anchor_without_the_key_is_caught(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    anchor = json.loads(ledger.anchor_path.read_text())
    anchor["count"] = 1
    anchor["head"] = lines(ledger)[0]["hash"]
    ledger.anchor_path.write_text(json.dumps(anchor))
    rewrite(ledger, lines(ledger)[:1])
    report = ledger.verify()
    assert not report.ok and "anchor_invalid" in {p.kind for p in report.problems}


def test_a_deleted_log_with_its_anchor_left_behind_is_caught(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 2)
    ledger.path.unlink()
    report = ledger.verify()
    assert not report.ok and report.problems[0].kind == "log_missing"


def test_the_wrong_key_fails_every_signature(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    report = Ledger(ledger.path, OTHER_KEY, clock=Clock()).verify()
    assert not report.ok
    assert {report.status[i] for i in (1, 2, 3)} == {"mac_invalid"}


def test_a_garbled_line_is_reported_with_its_number(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    raw = ledger.path.read_text(encoding="utf-8").splitlines()
    raw[1] = raw[1][: len(raw[1]) // 2]
    ledger.path.write_text("\n".join(raw) + "\n", encoding="utf-8")
    report = ledger.verify()
    assert report.status[2] == "bad_json" and not report.ok
    assert "line 2" in report.describe()


def test_a_blank_line_and_binary_junk_are_reported_not_crashed_on(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 2)
    with open(ledger.path, "ab") as fh:
        fh.write(b"\n\xff\xfe\x00junk\n")
    report = ledger.verify()
    assert not report.ok and {"blank_line", "bad_json"} <= {p.kind for p in report.problems}


def test_a_malformed_but_well_hashed_entry_is_refused_at_the_door_and_flagged_if_found(tmp_path):
    from ipo_note.audit import ledger as mod

    ledger = make(tmp_path)
    add(ledger, 1)
    rows = lines(ledger)
    row = dict(rows[0])
    row["actor"] = "A"  # too short for the model
    row["hash"] = mod._digest(row["prev_hash"], row)
    row["mac"] = mod._mac(KEY, row["seq"], row["hash"])
    rewrite(ledger, [row])
    assert "bad_entry" in {p.kind for p in ledger.verify().problems}


def test_a_roll_back_of_log_and_anchor_together_is_caught_against_an_outside_copy(tmp_path):
    ledger = make(tmp_path)
    entries = add(ledger, 4)
    outside_copy = (4, entries[-1].hash)  # what an operator emailed to themselves earlier
    old_log = lines(ledger)[:2]
    old_anchor = {"v": 1, "count": 2, "head": old_log[-1]["hash"], "at": "2026-12-16T10:00:00+05:30"}
    from ipo_note.audit import ledger as mod

    old_anchor["mac"] = mod._anchor_mac(KEY, 2, old_log[-1]["hash"])
    rewrite(ledger, old_log)
    ledger.anchor_path.write_text(json.dumps(old_anchor))
    assert ledger.verify().ok  # on its own, the rolled-back state looks perfect
    report = ledger.verify(expect=outside_copy)
    assert not report.ok and report.problems[-1].kind == "expectation_failed"


def test_an_outside_copy_that_matches_passes(tmp_path):
    ledger = make(tmp_path)
    entries = add(ledger, 3)
    add(ledger, 2)  # the log has moved on since the copy
    assert ledger.verify(expect=(3, entries[-1].hash)).ok


# ------------------------------------------------------------------------------------------ crashes


def test_a_torn_last_line_is_reported_and_nothing_is_written_on_top_of_it(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 2)
    with open(ledger.path, "ab") as fh:
        fh.write(b'{"seq":3,"at":"2026')
    report = ledger.verify()
    assert not report.ok and report.problems[0].kind == "incomplete_last_line"
    with pytest.raises(LedgerError, match="refusing to add"):
        add(ledger)
    assert ledger.path.read_bytes().endswith(b'"2026')  # untouched


def test_an_anchor_one_step_behind_after_a_crash_is_healed_by_the_next_entry(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    # simulate a stop between writing the log and writing the anchor of entry 3
    rows = lines(ledger)
    from ipo_note.audit import ledger as mod

    ledger.anchor_path.write_text(json.dumps({"v": 1, "count": 2, "head": rows[1]["hash"], "at": "x",
                                              "mac": mod._anchor_mac(KEY, 2, rows[1]["hash"])}))
    report = ledger.verify()
    assert report.ok and report.problems and report.problems[0].kind == "anchor_behind"
    add(ledger)
    assert ledger.verify().ok and not ledger.verify().problems
    assert json.loads(ledger.anchor_path.read_text())["count"] == 4


def test_a_broken_trail_is_never_extended(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    rows = lines(ledger)
    rows[0]["actor"] = "Forged Name"
    rewrite(ledger, rows)
    before = ledger.path.read_bytes()
    with pytest.raises(LedgerError, match="refusing to add"):
        add(ledger)
    assert ledger.path.read_bytes() == before


# ----------------------------------------------------------------------------------------- concurrency


def test_concurrent_writers_never_split_the_chain(tmp_path):
    path = tmp_path / "audit.jsonl"
    errors: list[Exception] = []

    def worker(n: int) -> None:
        mine = Ledger(path, KEY)  # separate objects, as separate requests would have
        try:
            for i in range(12):
                mine.append(actor=f"user {n}", action=AuditAction.NOTE_ADDED, subject=f"S{n}-{i}")
        except Exception as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors[:1]
    report = Ledger(path, KEY).verify()
    assert report.ok and report.entries == 72
    seqs = [json.loads(x)["seq"] for x in path.read_text(encoding="utf-8").splitlines()]
    assert seqs == list(range(1, 73))


# ---------------------------------------------------------------------------------------- idempotency


def test_an_event_from_saved_state_is_recorded_once(tmp_path):
    ledger = make(tmp_path)
    first = ledger.append_once("g0:abc", actor="Asha Rao", action=AuditAction.POLICY_CONFIRMED, subject="policy:1")
    again = ledger.append_once("g0:abc", actor="Asha Rao", action=AuditAction.POLICY_CONFIRMED, subject="policy:1")
    other = ledger.append_once("g0:def", actor="Asha Rao", action=AuditAction.POLICY_CONFIRMED, subject="policy:1")
    assert first is not None and again is None and other is not None
    assert Ledger(ledger.path, KEY).has_item("g0:abc") and ledger.verify().entries == 2


# ----------------------------------------------------------------------------------------- the events


def _state() -> RunState:
    at = datetime(2026, 12, 16, 9, 30, tzinfo=IST)
    return RunState(
        confirmation=PolicyConfirmation(version="DEMO-2026.1", source_sha256="a" * 64, confirmed_by="Head of Treasury",
                                        confirmed_at=at, readings={"MB-RATING": "bank_facilities",
                                                                   "MB-ALLOT": "alone"}),
        decisions=(ReviewerDecision(test_id="MB-LEGAL", status=ComplianceStatus.COMPLIANT,
                                    rationale="Read the litigation summary; nothing is material.",
                                    decided_by="Credit officer", decided_at=at, evidence=("RHP p.290",)),),
        resolutions=(Resolution(exception_id="EXC-CON-12345678", fingerprint="b" * 64, kind=ResolutionKind.SELECTED,
                                selected_value="NSEINFO-1:issue.lot_size", source="NSE circular p.2",
                                rationale="The exchange notice is later than the offer document.",
                                resolved_by="Checker One", resolved_at=at),),
        notes={"MB-RATING": "Outlook confirmed on the agency website."},
    )


def test_gate_actions_are_recorded_once_each_and_replaying_the_state_adds_nothing(tmp_path):
    ledger = make(tmp_path)
    added = record_state(ledger, _state(), actor="operator")
    actions = [e.action for e in added]
    assert actions.count(AuditAction.POLICY_CONFIRMED) == 1 and actions.count(AuditAction.READING_ADOPTED) == 2
    assert AuditAction.DECISION_RECORDED in actions and AuditAction.EXCEPTION_RESOLVED in actions
    assert AuditAction.NOTE_ADDED in actions and len(added) == 6
    assert record_state(ledger, _state(), actor="operator") == []
    assert ledger.verify().ok and ledger.verify().entries == 6


def test_the_person_named_is_the_actor_and_the_time_they_stated_is_kept_apart_from_the_ledgers(tmp_path):
    ledger = make(tmp_path)
    record_state(ledger, _state(), actor="operator")
    by_action = {e.action: e for e in ledger.entries()}
    assert by_action[AuditAction.POLICY_CONFIRMED].actor == "Head of Treasury"
    assert by_action[AuditAction.DECISION_RECORDED].actor == "Credit officer"
    assert by_action[AuditAction.EXCEPTION_RESOLVED].actor == "Checker One"
    assert by_action[AuditAction.NOTE_ADDED].actor == "operator"
    decision = by_action[AuditAction.DECISION_RECORDED]
    assert decision.detail["stated_at"] == "2026-12-16T09:30:00+05:30"
    assert decision.at > datetime(2026, 12, 16, 10, tzinfo=IST)  # the ledger's own clock, not the person's


def test_a_changed_decision_is_a_new_entry_not_a_silent_replacement(tmp_path):
    ledger = make(tmp_path)
    record_state(ledger, _state(), actor="operator")
    state = _state()
    changed = state.decisions[0].model_copy(update={"status": ComplianceStatus.BREACHED,
                                                    "rationale": "On reflection the case is material."})
    added = record_state(ledger, state.model_copy(update={"decisions": (changed,)}), actor="operator")
    assert len(added) == 1 and added[0].detail["status"] == "breached"
    assert ledger.verify().entries == 7  # the earlier decision is still there


@pytest.fixture(scope="module")
def result():
    profile = load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))
    return assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))


def test_a_run_and_its_files_are_recorded_with_their_digests(tmp_path, result):
    out = tmp_path / "working.xlsx"
    out.write_bytes(b"workbook bytes")
    ledger = make(tmp_path)
    added = record_run(ledger, result, actor="operator", profile="demo", outputs=[out])
    run, export = added
    assert run.action is AuditAction.RUN_CREATED and run.run == result.fingerprint
    assert run.detail["board"] == "mainboard" and run.detail["findings_blocking"] == len(result.exception_summary.blocking)
    assert export.action is AuditAction.OUTPUT_EXPORTED and export.subject == "working.xlsx"
    assert export.detail["sha256"] == file_digest(out) and export.detail["bytes"] == len(b"workbook bytes")
    out.write_bytes(b"edited afterwards")
    assert export.detail["sha256"] != file_digest(out)  # a file changed after the run no longer matches its record


# ---------------------------------------------------------------------------------------------- export


def _read_csv(path: Path) -> list[list[str]]:
    return list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))


def test_the_export_lists_every_entry_with_its_check_and_is_logged(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    out = tmp_path / "trail.csv"
    report = ledger.export_csv(out, actor="Asha Rao")
    assert report.ok
    rows = _read_csv(out)
    assert rows[0][0] == "seq" and rows[0][-1] == "check" and len(rows) == 4
    assert [r[-1] for r in rows[1:]] == ["ok", "ok", "ok"]
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")  # a byte-order mark, so Excel reads the rupee sign
    last = ledger.entries()[-1]
    assert last.action is AuditAction.LEDGER_EXPORTED and last.detail["rows"] == 3
    assert last.detail["sha256"] == file_digest(out)


def test_the_export_of_a_tampered_trail_marks_the_row_and_does_not_log_over_it(tmp_path):
    ledger = make(tmp_path)
    add(ledger, 3)
    rows = lines(ledger)
    rows[1]["subject"] = "CHANGED"
    rewrite(ledger, rows)
    out = tmp_path / "trail.csv"
    report = ledger.export_csv(out)
    assert not report.ok
    assert [r[-1] for r in _read_csv(out)[1:]] == ["ok", "hash_mismatch", "ok"]
    assert len(lines(ledger)) == 3  # no export entry was written onto a failing trail


def test_a_cell_that_a_spreadsheet_would_run_is_made_inert(tmp_path):
    ledger = make(tmp_path)
    ledger.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject='=HYPERLINK("http://example.org","x")',
                  detail={"note": "+1+1"})
    out = tmp_path / "trail.csv"
    ledger.export_csv(out)
    cell = _read_csv(out)[1][5]
    assert cell.startswith("'=HYPERLINK")


# -------------------------------------------------------------------------------------------- the key


def test_the_key_comes_from_the_environment_or_a_file_created_once(tmp_path):
    env = {"IPO_NOTE_PROFILE": "demo", "IPO_NOTE_PRIVATE_ROOT": str(tmp_path)}
    s = load_settings(env)
    assert load_key(s) is None  # asking for it never creates it
    created = load_key(s, create=True)
    assert created is not None and len(created) == 32
    assert load_key(s) == created and load_key(s, create=True) == created  # created once, then reused
    path = s.ledger_dir / "ledger.key"
    assert len(path.read_text().strip()) == 64
    from_env = load_key(load_settings({**env, "IPO_NOTE_LEDGER_KEY": "k" * 40}))
    assert from_env == b"k" * 40 and from_env != created


def test_a_short_key_is_refused_and_the_key_never_appears_in_a_printout():
    with pytest.raises(SettingsError, match="too short"):
        load_settings({"IPO_NOTE_LEDGER_KEY": "short"})
    s = load_settings({"IPO_NOTE_LEDGER_KEY": "s3cret-" + "x" * 40})
    assert "s3cret" not in repr(s) and "s3cret" not in str(s)


def test_a_damaged_key_file_is_reported_not_used(tmp_path):
    s = load_settings({"IPO_NOTE_PROFILE": "demo", "IPO_NOTE_PRIVATE_ROOT": str(tmp_path)})
    (s.ledger_dir / "ledger.key").write_text("not a key")
    with pytest.raises(LedgerError, match="damaged"):
        load_key(s)


def test_open_builds_the_trail_in_the_profiles_own_folder(tmp_path):
    s = load_settings({"IPO_NOTE_PROFILE": "demo", "IPO_NOTE_PRIVATE_ROOT": str(tmp_path)})
    ledger = Ledger.open(s)
    ledger.append(actor="Asha Rao", action=AuditAction.NOTE_ADDED, subject="X")
    assert ledger.path == s.ledger_dir / "audit.jsonl" and ledger.path.is_file()
    assert Ledger.open(s, create_key=False).verify().ok  # reopened with the same key


# ------------------------------------------------------------------------------------- the command line


@pytest.fixture
def trail_env(tmp_path, monkeypatch):
    monkeypatch.setenv("IPO_NOTE_PROFILE", "demo")
    monkeypatch.setenv("IPO_NOTE_PRIVATE_ROOT", str(tmp_path))
    monkeypatch.delenv("IPO_NOTE_LEDGER_KEY", raising=False)
    return load_settings()


def test_the_run_records_itself_and_its_files_and_refuses_to_pass_if_it_cannot(trail_env, result, tmp_path, capsys):
    from ipo_note.__main__ import _record_in_trail

    out = tmp_path / "working.xlsx"
    out.write_bytes(b"bytes")
    assert _record_in_trail(trail_env, result, RunState(), [out], actor="Asha Rao", profile="demo") == 0
    text = capsys.readouterr().out
    assert "created the signing key" in text and "2 entries added" in text and "verified" in text
    assert _record_in_trail(trail_env, result, RunState(), [out], actor="Asha Rao", profile="demo") == 0
    assert "created the signing key" not in capsys.readouterr().out  # the key is made once
    ledger = Ledger.open(trail_env, create_key=False)
    assert ledger.verify().entries == 4
    rows = lines(ledger)
    rows[0]["actor"] = "Someone Else"
    rewrite(ledger, rows)
    assert _record_in_trail(trail_env, result, RunState(), [out], actor="Asha Rao", profile="demo") == 5
    assert "AUDIT TRAIL NOT UPDATED" in capsys.readouterr().err


def test_audit_commands_verify_show_head_and_export(trail_env, capsys):
    from ipo_note.__main__ import main

    ledger = Ledger.open(trail_env)
    add(ledger, 3)
    assert main(["audit", "verify"]) == 0 and "3 entries, chain and signatures verified" in capsys.readouterr().out
    assert main(["audit", "show", "--tail", "2"]) == 0
    shown = capsys.readouterr().out.strip().splitlines()
    assert len(shown) == 2 and shown[-1].lstrip().startswith("3")
    assert main(["audit", "head"]) == 0
    head_line = capsys.readouterr().out.strip().splitlines()[-1].strip()
    assert main(["audit", "verify", "--expect", head_line]) == 0
    assert main(["audit", "verify", "--expect", "nonsense"]) == 2
    target = trail_env.ledger_dir.parent / "trail.csv"
    assert main(["audit", "export", "--out", str(target)]) == 0 and target.is_file()
    capsys.readouterr()
    rows = lines(ledger)
    rows[1]["subject"] = "CHANGED"
    rewrite(ledger, rows)
    assert main(["audit", "verify"]) == 1 and "FAILED" in capsys.readouterr().out
    assert main(["audit", "head"]) == 1  # no head is offered for copying from a trail that fails its check


def test_without_a_key_the_command_line_says_it_cannot_authenticate(trail_env, capsys):
    from ipo_note.__main__ import main

    add(Ledger.open(trail_env), 2)
    (trail_env.ledger_dir / "ledger.key").unlink()
    assert main(["audit", "verify"]) == 1 and "NOT checked" in capsys.readouterr().out
