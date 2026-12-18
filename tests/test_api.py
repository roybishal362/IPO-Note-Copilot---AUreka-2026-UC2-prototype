"""The HTTP API, driven the way the screens drive it: sign-in, the three gates, files, source pages, the trail, and
everything a page on another site, a stale screen or a wrong person must not be able to do. Synthetic data only."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from graph_fixtures import Rig, build_rig, demo_records

from ipo_note.api.app import create_app
from ipo_note.api.jobs import Jobs
from ipo_note.api.sessions import COOKIE, CSRF_HEADER, Sessions
from ipo_note.api.users import Directory, DirectoryError, Throttle, UserRecord, add_user, hash_password, verify_password
from ipo_note.audit.ledger import AuditAction
from ipo_note.config.loader import load_profile
from ipo_note.graph.actors import Role
from ipo_note.settings import load_settings

PERSONAS = [UserRecord(user_id="asha", name="Asha", roles=(Role.REVIEWER, Role.PREPARER)),
            UserRecord(user_id="ravi", name="Ravi", roles=(Role.CHECKER,)),
            UserRecord(user_id="meera", name="Meera", roles=(Role.APPROVER,)),
            UserRecord(user_id="zoe", name="Zoe", roles=(Role.AUDITOR,))]


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


def _pdf(path: Path, pages: int) -> str:
    pdf = pdfium.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(300, 400)
    pdf.save(str(path))
    pdf.close()
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Desk:
    """The app over a rig, and one browser per person."""

    def __init__(self, root: Path, profile: Any, *, jobs: Jobs | None = None) -> None:
        packs = root / "packs"
        (packs / "demo-pack").mkdir(parents=True)
        sha = _pdf(packs / "demo-pack" / "Issue Information.pdf", 2)
        records = [r.model_copy(update={"relative_path": "Issue Information.pdf", "sha256": sha})
                   if r.doc_id == "NSE-1" else r for r in demo_records()]
        self.rig: Rig = build_rig(root / "desk", profile, records=records)
        self.packs = packs
        self.jobs = jobs or Jobs(self.rig.clock, inline=True)
        self.app = create_app(self.rig.engine, Directory(PERSONAS, passwords_required=False),
                              packs_root=packs, jobs=self.jobs)
        self.browsers: list[TestClient] = []

    def browser(self, user_id: str | None = None) -> TestClient:
        client = TestClient(self.app)
        self.browsers.append(client)
        if user_id:
            r = client.post("/api/session", json={"user_id": user_id})
            assert r.status_code == 200, r.text
            client.headers[CSRF_HEADER] = r.json()["csrf"]
        return client

    def close(self) -> None:
        for b in self.browsers:
            b.close()
        self.jobs.close()
        self.rig.close()


@pytest.fixture
def desk(tmp_path, profile):
    d = Desk(tmp_path, profile)
    yield d
    d.close()


def answer(client: TestClient, run_id: str, cmd: dict[str, Any]) -> Any:
    return client.post(f"/api/runs/{run_id}/answer", json=cmd)


def status(client: TestClient, run_id: str) -> dict[str, Any]:
    r = client.get(f"/api/runs/{run_id}")
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def g0(desk: Desk, st: dict[str, Any]) -> dict[str, Any]:
    p = desk.rig.profile
    return {"kind": "g0.confirm", "token": st["token"],
            "policy": {"version": "DEMO-2026.1", "source_sha256": p.policy_checksum},
            "bank_params_sha256": p.files["bank_params"].sha256, "confirm_remaining_documents": True,
            "documents": [{"doc_id": "MYSTERY-1", "decision": "exclude", "reason": "not part of this issue"}]}


def to_g2(desk: Desk, asha: TestClient) -> str:
    r = asha.post("/api/runs", json={"pack": "demo-pack"})
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    assert answer(asha, run_id, g0(desk, status(asha, run_id))).status_code == 202
    while True:
        st = status(asha, run_id)
        blocking = [e for e in desk.rig.rt.result(desk.rig.values()).exceptions if e.blocks_approval]
        if not blocking:
            break
        e = blocking[0]
        cmd = {"kind": "g1.resolve", "token": st["token"], "exception_id": e.exception_id,
               "fingerprint": e.fingerprint, "resolution": "accepted", "rationale": "Accepted over the API for a test."}
        assert answer(asha, run_id, cmd).status_code == 202
    r = answer(asha, run_id, {"kind": "g1.complete", "token": st["token"], "confirm": True,
                              "note": "Majors left open for the checker."})
    assert r.status_code == 202, r.text
    assert status(asha, run_id)["stage"] == "G2"
    return run_id


# ------------------------------------------------------------------------------------------------ signing in


def test_only_health_and_the_persona_list_are_open_without_signing_in(desk):
    anon = desk.browser()
    assert anon.get("/api/health").json()["passwords_required"] is False
    assert [p["user_id"] for p in anon.get("/api/personas").json()["personas"]] == ["asha", "ravi", "meera", "zoe"]
    for path in ("/api/runs", "/api/packs", "/api/session", "/api/audit/verify", "/api/runs/RUN-1"):
        r = anon.get(path)
        assert r.status_code == 401 and r.json()["error"] == "signed_out", path
    assert anon.get("/api/docs").status_code == 404  # no interactive docs page to poke at


def test_signing_in_sets_a_cookie_scripts_cannot_read_and_records_it(desk):
    anon = desk.browser()
    r = anon.post("/api/session", json={"user_id": "Asha"})
    assert r.status_code == 200 and r.json()["user"] == {"user_id": "asha", "name": "Asha",
                                                         "roles": ["preparer", "reviewer"]}
    cookie = r.headers["set-cookie"]
    assert f"{COOKIE}=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/api" in cookie
    assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY"
    signed = [e for e in desk.rig.ledger.entries() if e.action is AuditAction.SIGNED_IN]
    assert [(e.actor, e.role) for e in signed] == [("asha", "preparer, reviewer")]


def test_a_refused_sign_in_says_nothing_about_who_exists_and_logs_no_typed_secret(desk):
    anon = desk.browser()
    for user in ("nobody", "Hunter2-typed-in-the-wrong-box"):
        r = anon.post("/api/session", json={"user_id": user, "password": "x"})
        assert r.status_code == 401 and r.json()["message"] == "That user id and password do not match."
    refused = [e for e in desk.rig.ledger.entries() if e.action is AuditAction.SIGN_IN_REFUSED]
    assert len(refused) == 2 and all(e.detail == {"user_id": None, "user_known": False} for e in refused)
    assert "Hunter2" not in (desk.rig.root / "private" / "audit.jsonl").read_text(encoding="utf-8")


def test_where_passwords_are_required_they_are_checked_and_guessing_is_stopped(tmp_path):
    fast = hash_password("correct horse battery", iterations=100_000)
    users = [UserRecord(user_id="asha", name="Asha", roles=(Role.REVIEWER,), password=fast)]
    with pytest.raises(DirectoryError, match="needs a password"):
        Directory([*users, UserRecord(user_id="ravi", name="Ravi", roles=(Role.CHECKER,))], passwords_required=True)
    now = [0.0]
    directory = Directory(users, passwords_required=True, throttle=Throttle(limit=3, window=900, clock=lambda: now[0]))
    assert directory.personas() == []  # nobody is listed where passwords are required
    assert directory.authenticate("asha", "correct horse battery").user_id == "asha"
    for _ in range(3):
        with pytest.raises(PermissionError, match="do not match"):
            directory.authenticate("asha", "wrong guess here")
    with pytest.raises(PermissionError, match="Too many attempts"):
        directory.authenticate("asha", "correct horse battery")  # even the right password waits out the window
    now[0] = 901.0
    assert directory.authenticate("asha", "correct horse battery").user_id == "asha"
    with pytest.raises(PermissionError, match="do not match"):
        directory.authenticate("asha", None)


def test_password_hashes_are_salted_and_checked_in_constant_form(tmp_path):
    a, b = hash_password("same password 123", iterations=100_000), hash_password("same password 123", iterations=100_000)
    assert a != b and a.startswith("pbkdf2_sha256$100000$")
    assert verify_password("same password 123", a) and not verify_password("same password 124", a)
    assert not verify_password("same password 123", "md5$1$x$y") and not verify_password("x", "garbage")
    with pytest.raises(ValueError, match="at least 12"):
        hash_password("short")
    path = tmp_path / "users.yaml"
    add_user(path, "asha", "Asha", ["reviewer"], "a long enough password")
    add_user(path, "asha", "Asha M", ["reviewer", "preparer"], "another long password")
    loaded = Directory.load(path, passwords_required=True)
    assert loaded.authenticate("asha", "another long password").roles == (Role.PREPARER, Role.REVIEWER)
    assert "another long password" not in path.read_text(encoding="utf-8")


def test_sessions_end_when_idle_or_too_old_and_on_sign_out(desk):
    now = [1000.0]
    sessions = Sessions(idle=60, absolute=300, clock=lambda: now[0])
    actor = PERSONAS[0].actor()
    token, _ = sessions.create(actor)
    now[0] += 59
    assert sessions.get(token) is not None
    now[0] += 61
    assert sessions.get(token) is None  # idle too long
    token, _ = sessions.create(actor)
    for _ in range(6):
        now[0] += 55
        sessions.get(token)
    assert sessions.get(token) is None  # kept busy, but past the absolute limit
    asha = desk.browser("asha")
    assert asha.delete("/api/session").status_code == 200
    assert asha.get("/api/runs").status_code == 401
    assert [e.actor for e in desk.rig.ledger.entries() if e.action is AuditAction.SIGNED_OUT] == ["asha"]


# ------------------------------------------------------------------------------------------- the guard rails


def test_a_change_without_the_csrf_header_or_as_a_form_is_refused(desk):
    asha = desk.browser("asha")
    csrf = asha.headers.pop(CSRF_HEADER)
    r = asha.post("/api/runs", json={"pack": "demo-pack"})
    assert r.status_code == 403 and "app's own screen" in r.json()["message"]
    r = asha.post("/api/runs", json={"pack": "demo-pack"}, headers={CSRF_HEADER: "forged"})
    assert r.status_code == 403
    r = asha.post("/api/runs", content="pack=demo-pack", headers={CSRF_HEADER: csrf,
                                                                   "content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 415
    r = asha.post("/api/runs", content=b"{" + b" " * 300_000 + b"}",
                  headers={CSRF_HEADER: csrf, "content-type": "application/json"})
    assert r.status_code == 413
    assert desk.rig.engine.runs() == []


def test_a_request_for_another_host_name_is_refused(desk):
    """A page on attacker.example that rebinds its name to 127.0.0.1 still sends its own name as the host."""
    anon = desk.browser()
    assert anon.get("/api/health", headers={"host": "attacker.example"}).status_code == 400
    assert anon.post("/api/session", json={"user_id": "asha"}, headers={"host": "attacker.example"}).status_code == 400


def test_only_the_apps_own_origin_may_call_with_credentials(desk):
    anon = desk.browser()
    ok = anon.options("/api/runs", headers={"origin": "http://localhost:3000", "access-control-request-method": "POST",
                                            "access-control-request-headers": "content-type,x-csrf-token"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert ok.headers["access-control-allow-credentials"] == "true"
    bad = anon.options("/api/runs", headers={"origin": "https://attacker.example",
                                             "access-control-request-method": "POST"})
    assert "access-control-allow-origin" not in bad.headers


def test_only_a_pack_in_the_packs_folder_can_be_started(desk):
    asha, zoe = desk.browser("asha"), desk.browser("zoe")
    assert asha.get("/api/packs").json()["packs"] == [{"name": "demo-pack", "files": 1, "kinds": ["pdf"]}]
    for name in ("../desk", "..", "C:\\Windows", "nope"):
        r = asha.post("/api/runs", json={"pack": name})
        assert r.status_code == 404 and r.json()["error"] == "not_found", name
    r = zoe.post("/api/runs", json={"pack": "demo-pack"})
    assert r.status_code == 403 and "cannot start a run" in r.json()["message"]
    r = asha.post("/api/runs", json={"pack": "demo-pack", "board": "neither"})
    assert r.status_code == 400 and "mainboard or sme" in r.json()["message"]


# ------------------------------------------------------------------------------------------------ the gates


def test_a_run_goes_from_start_to_approved_through_the_api_with_three_people(desk):
    asha, ravi, meera, zoe = (desk.browser(u) for u in ("asha", "ravi", "meera", "zoe"))
    run_id = to_g2(desk, asha)
    st = status(zoe, run_id)
    assert (st["status"], st["step"], st["job"]["state"], st["job"]["kind"]) == ("awaiting", "submit", "done",
                                                                                   "g1.complete")
    view = zoe.get(f"/api/runs/{run_id}/view").json()
    assert view["gate"] == "G2" and view["files_intact"] is True
    sha = st["bundle_sha256"]
    r = answer(asha, run_id, {"kind": "g2.submit", "token": st["token"], "bundle_sha256": sha})
    assert r.status_code == 202 and r.json()["status"]["step"] == "check"
    st = status(ravi, run_id)
    assert answer(ravi, run_id, {"kind": "g2.check", "token": st["token"], "bundle_sha256": sha,
                                 "verdict": "pass"}).status_code == 202
    st = status(meera, run_id)
    assert answer(meera, run_id, {"kind": "g2.approve", "token": st["token"], "bundle_sha256": sha,
                                  "verdict": "approve"}).status_code == 202
    st = status(zoe, run_id)
    assert st["status"] == "approved" and [st["signoff"][k]["by"] for k in ("prepared", "checked", "approved")] == [
        "asha", "ravi", "meera"]
    assert zoe.get("/api/runs").json()["runs"][0]["status"] == "approved"
    trail = zoe.get("/api/audit/entries", params={"run": run_id}).json()["entries"]
    assert {e["action"] for e in trail} >= {"run_created", "policy_confirmed", "signoff_approved", "gate_completed"}
    assert zoe.get("/api/audit/verify").json()["ok"] is True
    history = zoe.get(f"/api/runs/{run_id}/history").json()["history"]
    assert len(history) > 10


def test_refusals_come_back_with_the_request_in_words(desk):
    asha, ravi = desk.browser("asha"), desk.browser("ravi")
    run_id = asha.post("/api/runs", json={"pack": "demo-pack"}).json()["run_id"]
    st = status(asha, run_id)
    r = answer(asha, run_id, {**g0(desk, st), "token": "G0-0-0000000000000000"})
    assert r.status_code == 422 and r.json() == {"error": "refused", "message": (
        "This answer was given to a screen that has since changed. Reload the run and answer again.")}
    r = answer(ravi, run_id, g0(desk, st))
    assert r.status_code == 422 and "needs the role reviewer" in r.json()["message"]
    r = answer(asha, run_id, {"kind": "g9.nothing", "token": st["token"]})
    assert r.status_code == 422 and r.json()["error"] == "refused"
    assert status(asha, run_id)["token"] == st["token"]  # nothing moved
    r = asha.post(f"/api/runs/{run_id}/answer", json=["not", "an", "answer"])
    assert r.status_code == 422 and r.json()["error"] == "invalid"
    r = asha.post("/api/session", json={"user_id": "a"})
    assert r.status_code == 422 and r.json()["message"].startswith("user_id:")
    assert asha.get("/api/runs/RUN-20990101-deadbeef").status_code == 404
    assert asha.get("/api/runs/..%2F..%2Fetc").status_code == 404
    r = asha.post("/api/runs/RUN-20990101-deadbeef/answer", json={"kind": "g0.confirm"})
    assert r.status_code == 404 and r.json()["error"] == "unknown_run"


def test_a_second_answer_while_the_first_is_being_worked_is_refused(tmp_path, profile):
    gate = threading.Event()
    d = Desk(tmp_path, profile, jobs=Jobs(lambda: d.rig.clock(), workers=1))
    try:
        asha = d.browser("asha")
        run_id = asha.post("/api/runs", json={"pack": "demo-pack"}).json()["run_id"]
        for _ in range(200):
            if status(asha, run_id)["status"] == "awaiting":
                break
            threading.Event().wait(0.05)
        d.jobs.submit(run_id, "slow", "asha", gate.wait)  # stands for a long extraction
        st = status(asha, run_id)
        assert st["status"] == "running"
        r = answer(asha, run_id, g0(d, st))
        assert r.status_code == 409 and r.json()["error"] == "busy"
        assert asha.get(f"/api/runs/{run_id}/view").json() == {"gate": None, "status": "running"}
    finally:
        gate.set()
        d.close()


def test_resume_is_for_a_failed_run_and_for_people_who_may_start_one(tmp_path, profile):
    d = Desk(tmp_path, profile)
    try:
        d.rig.failures["extract"] = 1
        asha, zoe = d.browser("asha"), d.browser("zoe")
        run_id = asha.post("/api/runs", json={"pack": "demo-pack"}).json()["run_id"]
        answer(asha, run_id, g0(d, status(asha, run_id)))
        assert status(asha, run_id)["status"] == "failed"
        assert zoe.post(f"/api/runs/{run_id}/resume", json={}).status_code == 403
        assert asha.post(f"/api/runs/{run_id}/resume", json={}).status_code == 202
        assert status(asha, run_id)["stage"] == "G1"
        assert asha.post(f"/api/runs/{run_id}/resume", json={}).status_code == 409
        resumed = [e for e in d.rig.ledger.entries() if e.action is AuditAction.RUN_RESUMED]
        assert [(e.actor, e.subject) for e in resumed] == [("asha", "extract")]
    finally:
        d.close()


def test_the_event_stream_sends_the_status_as_it_stands(desk):
    asha, ravi, meera = desk.browser("asha"), desk.browser("ravi"), desk.browser("meera")
    run_id = to_g2(desk, asha)
    for who, kind, extra in ((asha, "g2.submit", {}), (ravi, "g2.check", {"verdict": "pass"}),
                             (meera, "g2.approve", {"verdict": "approve"})):
        st = status(who, run_id)
        answer(who, run_id, {"kind": kind, "token": st["token"], "bundle_sha256": st["bundle_sha256"], **extra})
    with asha.stream("GET", f"/api/runs/{run_id}/events") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    event, data = body.strip().split("\n", 1)
    assert event == "event: status" and json.loads(data.removeprefix("data: "))["status"] == "approved"
    assert asha.get("/api/runs/RUN-20990101-deadbeef/events").status_code == 404


# ------------------------------------------------------------------------------------------------ files


def test_rendered_files_are_served_only_by_name_and_only_while_unchanged(desk):
    asha, zoe = desk.browser("asha"), desk.browser("zoe")
    run_id = to_g2(desk, asha)
    versions = zoe.get(f"/api/runs/{run_id}/versions").json()
    assert versions["current"] == 1 and [v["version"] for v in versions["versions"]] == [1]
    entry = next(f for f in versions["versions"][0]["files"] if f["name"].endswith(".xlsx"))
    r = zoe.get(f"/api/runs/{run_id}/files/1/{entry['name']}")
    assert r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == entry["sha256"]
    assert "attachment" in r.headers["content-disposition"]
    taken = [e for e in desk.rig.ledger.entries() if e.action is AuditAction.FILE_DOWNLOADED]
    assert [(e.actor, e.subject, e.detail["version"]) for e in taken] == [("zoe", entry["name"], 1)]
    for name in ("..%2F..%2Fprivate%2Faudit.jsonl", "audit.jsonl", "nothing.xlsx"):
        assert zoe.get(f"/api/runs/{run_id}/files/1/{name}").status_code == 404, name
    assert zoe.get(f"/api/runs/{run_id}/files/7/{entry['name']}").status_code == 404
    path = desk.rig.rt.version_dir(run_id, 1) / entry["name"]
    path.write_bytes(path.read_bytes() + b"\0")
    r = zoe.get(f"/api/runs/{run_id}/files/1/{entry['name']}")
    assert r.status_code == 409 and "changed or gone" in r.json()["message"]


def test_a_source_page_is_shown_as_an_image_from_the_document_the_run_read(desk):
    asha = desk.browser("asha")
    run_id = asha.post("/api/runs", json={"pack": "demo-pack"}).json()["run_id"]
    r = asha.get(f"/api/runs/{run_id}/documents/NSE-1/pages/1")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert asha.get(f"/api/runs/{run_id}/documents/NSE-1/pages/3").status_code == 404
    assert asha.get(f"/api/runs/{run_id}/documents/NOPE-1/pages/1").status_code == 404
    assert asha.get(f"/api/runs/{run_id}/documents/RHP-1/pages/1").status_code == 404  # not in the folder
    (desk.packs / "demo-pack" / "Issue Information.pdf").write_bytes(b"%PDF-1.7 replaced")
    r = asha.get(f"/api/runs/{run_id}/documents/NSE-1/pages/2")
    assert r.status_code == 409 and "changed since the run read it" in r.json()["message"]


def test_the_policy_page_shows_the_rules_as_transcribed_and_never_more_than_counts_of_the_banks_lists(desk):
    zoe = desk.browser("zoe")
    assert desk.browser().get("/api/policy").status_code == 401
    r = zoe.get("/api/policy")
    assert r.status_code == 200, r.text
    body = r.json()
    p = desk.rig.profile
    assert body["policy"]["rules_file_sha256"] == p.policy_checksum
    assert body["bank"]["sha256"] == p.files["bank_params"].sha256
    tests = [t for board in body["boards"].values() for t in board]
    assert tests and all(t["rule"] and t["clause"] for t in tests)
    assert {t["id"] for t in tests if t["reading_at_g0"]} >= {"MB-FLOAT"}
    assert all(len(t["readings"]) > 1 for t in tests if t["reading_at_g0"])
    # the bank's holdings and relationships are counted, never listed
    assert isinstance(body["bank"]["exposure"]["holdings"], int) and isinstance(body["bank"]["relationships"], int)
    assert body["model"]["classes_that_may_reach_a_model"] == ["public"]
