"""The run engine: start a run, ask where it is, answer a gate, resume after a failure.

This is what the API, the command line and the tests call. It owns the SQLite checkpointer, serialises the calls on one
run, keeps LangSmith tracing off, and never lets a refused answer reach the graph (see `gates`).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from langsmith import tracing_context
from pydantic import Field

from ipo_note.audit.ledger import AuditAction
from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.graph import gates, views
from ipo_note.graph.actors import Actor, Step
from ipo_note.graph.build import build_graph
from ipo_note.graph.commands import parse_command, reviewer_to_json
from ipo_note.graph.gates import CommandRejected
from ipo_note.graph.runtime import Runtime
from ipo_note.graph.state import stamp
from ipo_note.pipeline import RunState
from ipo_note.records import Frozen

Status = Literal["awaiting", "running", "stalled", "failed", "approved"]


class UnknownRun(KeyError):
    pass


class NotWaiting(RuntimeError):
    """The run is not at a gate: it is working, has failed, or is finished."""


class NotAllowed(PermissionError):
    pass


class RunStatus(Frozen):
    run_id: str
    label: str
    profile: str
    started_by: str
    started_at: str
    status: Status
    stage: str  # the step that is next, or the gate that is waiting; "done" when approved
    gate: str | None = None
    step: str | None = None  # at G2: submit, check or approve
    awaiting_roles: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    token: str | None = None
    version: int = 0
    working_version: int | None = None
    bundle_sha256: str | None = None
    fingerprint: str | None = None
    blocked: str | None = None
    rejection: dict[str, str] | None = None
    error: str | None = None
    signoff: dict[str, Any] = Field(default_factory=dict)
    returns: tuple[dict[str, Any], ...] = ()
    timeline: tuple[dict[str, Any], ...] = ()


class RunSummary(Frozen):
    run_id: str
    label: str
    profile: str
    started_by: str
    started_at: str
    status: str
    stage: str
    version: int
    updated_at: str


class RunIndex:
    """A small list of runs for the Runs screen. The checkpoints are the truth; this only saves reading them all."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with self._open() as db:
            db.execute("CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, label TEXT, profile TEXT, "
                       "started_by TEXT, started_at TEXT, status TEXT, stage TEXT, version INTEGER, updated_at TEXT)")

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(str(self.path), timeout=15)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def save(self, s: RunStatus, at: str) -> None:
        with self._open() as db:
            db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
                       (s.run_id, s.label, s.profile, s.started_by, s.started_at, s.status, s.stage, s.version, at))
        # sqlite3's context manager commits; the connection is closed when it is collected

    def list(self) -> list[RunSummary]:
        db = self._open()
        try:
            rows = db.execute("SELECT run_id,label,profile,started_by,started_at,status,stage,version,updated_at "
                              "FROM runs ORDER BY started_at DESC, run_id DESC").fetchall()
        finally:
            db.close()
        return [RunSummary(run_id=r[0], label=r[1], profile=r[2], started_by=r[3], started_at=r[4], status=r[5],
                           stage=r[6], version=r[7], updated_at=r[8]) for r in rows]


class RunEngine:
    def __init__(self, runtime: Runtime) -> None:
        self.rt = runtime
        self._conn = sqlite3.connect(str(runtime.db_path), check_same_thread=False)
        self._saver = SqliteSaver(self._conn)
        self.graph = build_graph(runtime, self._saver)
        self.index = RunIndex(runtime.root / "index.sqlite")
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self._active: set[str] = set()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------------------------------ starting

    def check_start(self, pack: Path, actor: Actor, *, board: str | None = None) -> Path:
        """What `start` would refuse, said before any work begins. Returns the folder, resolved."""
        if not actor.may(Step.START):
            raise NotAllowed(f"{actor.user_id} cannot start a run: it needs the role operator, preparer or reviewer")
        folder = Path(pack).resolve()
        if not folder.is_dir():
            raise FileNotFoundError(f"{folder} is not a folder of documents")
        if board not in (None, "mainboard", "sme"):
            raise ValueError("the board is mainboard or sme")
        return folder

    def new_run_id(self) -> str:
        return self.rt.new_id(self.rt.clock())

    def start(self, pack: Path, actor: Actor, *, board: str | None = None, run_id: str | None = None) -> RunStatus:
        """Register the pack and run until gate G0. `run_id` lets a caller name the run before it starts, so a
        screen can follow it while the documents are read."""
        pack = self.check_start(pack, actor, board=board)
        now = self.rt.clock()
        run_id = run_id or self.rt.new_id(now)
        if self.graph.get_state(self._config(run_id)).values:
            raise ValueError(f"run {run_id} already exists")
        at = now.isoformat(timespec="seconds")
        initial: dict[str, Any] = {
            "run_id": run_id, "label": pack.name, "profile": self.rt.profile.profile.value, "pack_root": str(pack),
            "started_by": actor.user_id, "started_at": at, "board": board,
            "reviewer": reviewer_to_json(ReviewerInputs()), "snapshots": {},
            "run_state": RunState().model_dump(mode="json"), "g0_iter": 0, "g1_iter": 0, "g2_iter": 0,
            "g1_done": False, "blocked": None, "rejection": None, "fingerprint": None, "version": 0, "bundle": None,
            "bundles": [], "makers": [], "signoff": {}, "returns": [], "approved": False,
            "timeline": [stamp("start", at, f"Started by {actor.user_id}", actor=actor.user_id)]}
        with self._lock(run_id):
            return self._advance(run_id, initial)

    # ------------------------------------------------------------------------------------------ asking

    def status(self, run_id: str) -> RunStatus:
        snap = self.graph.get_state(self._config(run_id))
        values: Mapping[str, Any] = snap.values
        if not values:
            raise UnknownRun(run_id)
        waiting = self._waiting(snap)
        error = next((t.error for t in snap.tasks if t.error), None)
        approved = bool(values.get("approved"))
        status: Status
        if approved:
            status = "approved"
        elif error:
            status = "failed"
        elif waiting is not None:
            status = "awaiting"
        else:
            status = "running" if run_id in self._active else "stalled"
        stage = "done" if approved else (waiting["gate"] if waiting else (snap.next[0] if snap.next else "done"))
        return RunStatus(
            run_id=run_id, label=str(values.get("label") or run_id), profile=str(values.get("profile")),
            started_by=str(values.get("started_by")), started_at=str(values.get("started_at")), status=status,
            stage=stage, gate=waiting["gate"] if waiting else None, step=(waiting or {}).get("step"),
            awaiting_roles=tuple((waiting or {}).get("awaiting", ())), actions=tuple((waiting or {}).get("actions", ())),
            token=(waiting or {}).get("token"), version=int(values.get("version", 0)),
            working_version=(waiting or {}).get("version") if waiting and waiting["gate"] == "G1" else None,
            bundle_sha256=((values.get("bundle") or {}).get("sha256")), fingerprint=values.get("fingerprint"),
            blocked=values.get("blocked"), rejection=values.get("rejection"),
            error=(str(error)[:500] if error else None), signoff=dict(values.get("signoff") or {}),
            returns=tuple(values.get("returns") or ()), timeline=tuple(values.get("timeline") or ()))

    def runs(self) -> list[RunSummary]:
        return self.index.list()

    def values(self, run_id: str) -> dict[str, Any]:
        """The saved state, for the views. Read-only: nothing here changes a run."""
        snap = self.graph.get_state(self._config(run_id))
        if not snap.values:
            raise UnknownRun(run_id)
        return dict(snap.values)

    def view(self, run_id: str) -> dict[str, Any] | None:
        """What the waiting gate shows its reader (or, once approved, the final package). None while a step runs."""
        snap = self.graph.get_state(self._config(run_id))
        if not snap.values:
            raise UnknownRun(run_id)
        waiting = self._waiting(snap)
        gate = waiting["gate"] if waiting else ("G2" if snap.values.get("approved") else None)
        return None if gate is None else views.view(snap.values, gate, self.rt)

    def history(self, run_id: str) -> list[dict[str, Any]]:
        """Every checkpoint, oldest first: what the run looked like after each step and each answer."""
        out = []
        for snap in self.graph.get_state_history(self._config(run_id)):
            out.append({"step": snap.metadata.get("step"), "next": list(snap.next), "created_at": snap.created_at,
                        "checkpoint_id": snap.config["configurable"]["checkpoint_id"]})
        return list(reversed(out))

    # ------------------------------------------------------------------------------------------ answering

    def check(self, run_id: str, command: Any, actor: Actor) -> None:
        """What `answer` would refuse, without changing anything: lets a caller refuse at once and do the work later."""
        self._plan(run_id, command, actor, self.rt.clock())

    def busy(self, run_id: str) -> bool:
        return run_id in self._active

    def answer(self, run_id: str, command: Any, actor: Actor) -> RunStatus:
        """Give the waiting gate an answer. `CommandRejected` says why it was refused; the run is untouched."""
        with self._lock(run_id):
            now = self.rt.clock()
            self._plan(run_id, command, actor, now)  # raises CommandRejected
            cmd = parse_command(command)
            # Only what the caller sent. The graph reads the command again, and an entry left out of a change must
            # stay left out (kept as it was), not come back as an explicit empty that clears it.
            sent = {**cmd.model_dump(mode="json", exclude_unset=True), "kind": cmd.kind}
            payload = {"actor": actor.model_dump(mode="json"), "at": now.isoformat(), "command": sent}
            return self._advance(run_id, Command(resume=payload))

    def resume(self, run_id: str, actor: Actor) -> RunStatus:
        """Carry on from the last checkpoint after a failure or a crash. It is the same step again, not a new run."""
        if not (actor.may(Step.START) or actor.may(Step.G0)):
            raise NotAllowed(f"{actor.user_id} cannot resume a run")
        with self._lock(run_id):
            status = self.status(run_id)
            if status.status not in ("failed", "stalled"):
                raise NotWaiting(f"run {run_id} is {status.status}; there is nothing to resume")
            self.rt.ledger().append(actor=actor.user_id, action=AuditAction.RUN_RESUMED, subject=status.stage,
                                    role=actor.role_label, run=run_id,
                                    detail={"stage": status.stage, "after": (status.error or status.status)[:300]})
            return self._advance(run_id, None)

    # ------------------------------------------------------------------------------------------ inside

    def _plan(self, run_id: str, command: Any, actor: Actor, now: datetime) -> None:
        snap = self.graph.get_state(self._config(run_id))
        if not snap.values:
            raise UnknownRun(run_id)
        waiting = self._waiting(snap)
        if waiting is None:
            raise NotWaiting(f"run {run_id} is not waiting for anyone ({self.status(run_id).status})")
        gates.plan(snap.values, waiting, command, actor, now, self.rt)

    def _waiting(self, snap: Any) -> dict[str, Any] | None:
        """The waiting gate's question as it stands now.

        The stored question was asked when the gate opened. If the profile or the store changed while the run waited
        (refreshed bank figures, a new policy file), its token no longer matches any screen, and every answer would be
        refused for good. The gate asks again with the current token when it resumes, so the current question is the
        one a screen shows, the status reports and an answer is checked against: an answer to an older screen is
        still refused."""
        stored = next((i.value for t in snap.tasks for i in t.interrupts), None)
        if stored is None or not snap.values:
            return stored
        try:
            return gates.prompt(snap.values, stored["gate"], self.rt)
        except Exception:  # noqa: BLE001 - a question that cannot be worked out now is shown as it was asked
            return stored

    def _config(self, run_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": run_id}}

    def _lock(self, run_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(run_id, threading.Lock())

    def _advance(self, run_id: str, payload: Any) -> RunStatus:
        """Run the graph until it waits or ends. A step that fails leaves the run at its last checkpoint."""
        self._active.add(run_id)
        try:
            with tracing_context(enabled=False):  # tracing is off here whatever the environment says
                self.graph.invoke(payload, self._config(run_id))
        except CommandRejected:
            raise
        except Exception as exc:  # noqa: BLE001 - the step's own error is the answer: the run waits for a retry
            stage = self._next_stage(run_id)
            try:
                self.rt.record_failure(run_id, stage, f"{type(exc).__name__}: {exc}")
            except Exception:  # noqa: BLE001 - a failing trail must not hide the failure it was recording
                pass
        finally:
            self._active.discard(run_id)
        status = self.status(run_id)
        self.index.save(status, self.rt.clock().isoformat(timespec="seconds"))
        return status

    def _next_stage(self, run_id: str) -> str:
        try:
            snap = self.graph.get_state(self._config(run_id))
            return snap.next[0] if snap.next else "unknown"
        except Exception:  # noqa: BLE001
            return "unknown"


def describe(when: datetime | None) -> str:
    return "" if when is None else when.isoformat(timespec="seconds")
