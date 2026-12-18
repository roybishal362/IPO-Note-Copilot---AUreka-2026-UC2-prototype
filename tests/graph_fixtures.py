"""A rig for the run graph: the demo profile, fake document stages, the real file writers and a ledger with a fixed key.

The documents are synthetic (Demo Optics); the stages that would read PDFs are replaced by functions that hand back
the same fields every time, so a test spends its time on the gates, not on parsing. Building a run to a given point is
slow (the files are really written), so a module builds each point once and every test forks a copy of it.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_pipeline import demo_documents

from ipo_note.audit.ledger import AuditAction, AuditEntry, Ledger
from ipo_note.config.loader import ProfileConfig, load_profile
from ipo_note.graph.actors import Actor, Role
from ipo_note.graph.engine import RunEngine, RunStatus
from ipo_note.graph.gates import CommandRejected
from ipo_note.graph.runtime import Runtime, Stages
from ipo_note.records import IST, BuildClass, DocType, DocumentRecord
from ipo_note.render.bundle import render_bundle
from ipo_note.settings import REPO_ROOT, Profile, Settings
from ipo_note.verify.facts import DocumentFields

KEY = b"test-ledger-key-0123456789abcdef"
START = datetime(2026, 10, 14, 12, 0, tzinfo=IST)

ASHA = Actor(user_id="asha", name="Asha Menon", roles=(Role.REVIEWER, Role.PREPARER))  # does the work
BEN = Actor(user_id="ben", name="Ben Thomas", roles=(Role.REVIEWER,))  # a second reviewer
PAT = Actor(user_id="pat", name="Pat Roy", roles=(Role.PREPARER,))
RAVI = Actor(user_id="ravi", name="Ravi Iyer", roles=(Role.CHECKER,))
MEERA = Actor(user_id="meera", name="Meera Shah", roles=(Role.APPROVER,))
DUO = Actor(user_id="duo", name="Dev Uppal", roles=(Role.CHECKER, Role.APPROVER))  # holds both signing roles
OMAR = Actor(user_id="omar", name="Omar Khan", roles=(Role.OPERATOR,))
ZOE = Actor(user_id="zoe", name="Zoe Lal", roles=(Role.AUDITOR,))


class Clock:
    """Time the test controls; the graph reads it for the stamp of every answer and every pass."""

    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


def record(doc_id: str, file_name: str, doc_type: DocType, build_class: BuildClass) -> DocumentRecord:
    return DocumentRecord(
        doc_id=doc_id, file_name=file_name, relative_path=f"pack/{file_name}", doc_type=doc_type, pack_label="Unmarked",
        build_class=build_class, owner="synthetic", sha256=hashlib.sha256(doc_id.encode()).hexdigest(), size_bytes=1000,
        ingested_at=START, needs_confirmation=True)


def demo_records() -> list[DocumentRecord]:
    return [record("NSE-1", "Issue Information.pdf", DocType.NSE_ISSUE_INFO, BuildClass.PUBLIC),
            record("RHP-1", "Red Herring Prospectus.pdf", DocType.RHP, BuildClass.PUBLIC),
            record("ANCHOR-1", "Anchor letter.pdf", DocType.ANCHOR_LETTER, BuildClass.PUBLIC),
            record("MYSTERY-1", "mystery.pdf", DocType.UNKNOWN, BuildClass.UNKNOWN)]


@dataclass
class Rig:
    root: Path  # the private root: everything the run keeps is under it
    settings: Settings
    profile: ProfileConfig
    clock: Clock
    ledger: Ledger
    rt: Runtime
    engine: RunEngine
    calls: dict[str, int]
    seen: list[list[str]]  # the documents each extraction was given
    failures: dict[str, int]  # stage -> how many more times it should fail
    pack: Path
    traced: list[bool] = field(default_factory=list)

    @property
    def run_id(self) -> str:
        return self.engine.runs()[0].run_id

    def status(self) -> RunStatus:
        return self.engine.status(self.run_id)

    def values(self) -> dict[str, Any]:
        return self.engine.values(self.run_id)

    def close(self) -> None:
        self.engine.close()


def build_rig(root: Path, profile: ProfileConfig | None = None, *, records: list[DocumentRecord] | None = None,
              documents: Any = None, clock: Clock | None = None, failures: dict[str, int] | None = None) -> Rig:
    root.mkdir(parents=True, exist_ok=True)
    (root / "private").mkdir(exist_ok=True)
    settings = Settings(profile=Profile.DEMO, private_root=root / "private", repo_root=REPO_ROOT)
    profile = profile or load_profile(settings)
    pack = root / "pack"
    pack.mkdir(exist_ok=True)
    calls = {"ingest": 0, "extract": 0, "render": 0}
    seen: list[list[str]] = []
    failing = failures if failures is not None else {}
    registered = records if records is not None else demo_records()
    traced: list[bool] = []

    def ingest(pack_: Path, cache: Path, work: Path) -> list[DocumentRecord]:
        calls["ingest"] += 1
        return list(registered)

    def extract(recs: Any, pack_: Path, cache: Path) -> tuple[list[DocumentFields], dict[str, list[str]]]:
        calls["extract"] += 1
        seen.append([r.doc_id for r in recs])
        if failing.get("extract", 0) > 0:
            failing["extract"] -= 1
            raise RuntimeError("the disk is full")
        ids = {r.doc_id for r in recs}
        wanted = documents() if documents is not None else demo_documents()
        return [d for d in wanted if d.doc_id in ids], {}

    def render(result: Any, folder: Path, office: bool, trail: Any = None) -> Any:
        from langsmith.utils import tracing_is_enabled

        traced.append(tracing_is_enabled())
        calls["render"] += 1
        if failing.get("render", 0) > 0:
            failing["render"] -= 1
            raise RuntimeError("the printer is on fire")
        out = render_bundle(result, folder, office=False, trail=trail)
        if failing.get("parity", 0) > 0:  # Excel worked a formula out differently from the engine
            failing["parity"] -= 1
            out = replace(out, parity_failures=("Working!C12 evaluates to 1,200.00 where the engine has 1,250.00",))
        return out

    stages = Stages(ingest=ingest, extract=extract, reference=lambda recs, p, c: None, render=render)
    clk = clock or Clock()
    ledger = Ledger(root / "private" / "audit.jsonl", KEY)
    rt = Runtime(settings, profile, stages=stages, clock=clk, office=False, ledger=ledger)
    return Rig(root, settings, profile, clk, ledger, rt, RunEngine(rt), calls, seen, failing, pack, traced)


def fork(source: Path, destination: Path, profile: ProfileConfig | None = None, **kw: Any) -> Rig:
    """A private copy of a run that was built earlier, opened with fresh counters and a fresh clock."""
    shutil.copytree(source, destination)
    return build_rig(destination, profile, **kw)


class Rigs:
    """Every rig a test opens, so all of them are closed afterwards. `copy` forks a run built earlier by the module."""

    def __init__(self, where: Path, profile: ProfileConfig, built: dict[str, Path] | None = None) -> None:
        self.where, self.profile, self.built = where, profile, built or {}
        self.opened: list[Rig] = []

    def fresh(self, **kw: Any) -> Rig:
        rig = build_rig(self.where / f"fresh-{len(self.opened)}", self.profile, **kw)
        self.opened.append(rig)
        return rig

    def copy(self, name: str, **kw: Any) -> Rig:
        rig = fork(self.built[name], self.where / f"{name}-{len(self.opened)}", self.profile, **kw)
        self.opened.append(rig)
        return rig

    def close(self) -> None:
        for rig in self.opened:
            rig.close()


def refuse(rig: Rig, cmd: dict[str, Any], actor: Actor = ASHA, match: str = "") -> RunStatus:
    """The answer is refused, in words, and the run is exactly as it was."""
    before = rig.status()
    with pytest.raises(CommandRejected, match=match):
        rig.engine.answer(before.run_id, cmd, actor)
    after = rig.status()
    assert (after.stage, after.token, after.version, after.fingerprint, after.signoff) == (
        before.stage, before.token, before.version, before.fingerprint, before.signoff)
    return after


def entries(rig: Rig, action: AuditAction) -> list[AuditEntry]:
    return [e for e in rig.ledger.entries() if e.action is action]


def g0_command(rig: Rig, st: RunStatus, **kw: Any) -> dict[str, Any]:
    cmd: dict[str, Any] = {
        "kind": "g0.confirm", "token": st.token,
        "policy": {"version": "DEMO-2026.1", "source_sha256": rig.profile.policy_checksum},
        "bank_params_sha256": rig.profile.files["bank_params"].sha256, "confirm_remaining_documents": True,
        "documents": [{"doc_id": "MYSTERY-1", "decision": "exclude", "reason": "not part of this issue at all"}]}
    cmd.update(kw)
    return cmd


def settle(rig: Rig, st: RunStatus, actor: Actor = ASHA) -> RunStatus:
    """Accept every finding that blocks approval, one answer each, the way a reviewer would."""
    while True:
        values = rig.engine.values(st.run_id)
        result = rig.rt.result(values)
        blocking = [e for e in result.exceptions if e.blocks_approval]
        if not blocking:
            return st
        e = blocking[0]
        cmd: dict[str, Any] = {"kind": "g1.resolve", "token": st.token, "exception_id": e.exception_id,
                               "fingerprint": e.fingerprint, "resolution": "accepted",
                               "rationale": f"Looked at '{e.title[:40]}' and accepted it for the test."}
        if e.options:
            cmd.update(resolution="selected_value", selected_value=e.options[0].ref, source=e.options[0].source)
        st = rig.engine.answer(st.run_id, cmd, actor)


def complete(rig: Rig, st: RunStatus, actor: Actor = ASHA) -> RunStatus:
    cmd = {"kind": "g1.complete", "token": st.token, "confirm": True,
           "note": "The remaining major findings are for the checker's attention."}
    return rig.engine.answer(st.run_id, cmd, actor)


def to_g0(rig: Rig) -> RunStatus:
    return rig.engine.start(rig.pack, ASHA)


def to_g1(rig: Rig) -> RunStatus:
    st = to_g0(rig)
    return rig.engine.answer(st.run_id, g0_command(rig, st), ASHA)


def to_g2(rig: Rig) -> RunStatus:
    return complete(rig, settle(rig, to_g1(rig)))


def signoff(kind: str, st: RunStatus, **kw: Any) -> dict[str, Any]:
    return {"kind": kind, "token": st.token, "bundle_sha256": st.bundle_sha256, **kw}
