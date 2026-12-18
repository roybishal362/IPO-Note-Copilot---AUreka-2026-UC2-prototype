"""Work that takes longer than a request: reading a pack, extracting, rendering.

The API checks an answer at once (so a refusal comes back with the request) and then hands the graph's work to a
small pool of threads; the screen follows the run through its status. One job per run at a time: a second answer
while the first is still being worked is refused, not queued, so nobody's answer lands on a screen they never saw.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from typing import Any

from ipo_note.graph.gates import CommandRejected


class Busy(RuntimeError):
    """The run is still working on the last answer."""


class Jobs:
    def __init__(self, clock: Callable[[], datetime], *, workers: int = 2, inline: bool = False) -> None:
        self.clock = clock
        self.inline = inline  # tests: do the work in the caller's thread, so a test sees the result at once
        self._pool = None if inline else ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ipo-run")
        self._state: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def busy(self, run_id: str) -> bool:
        with self._lock:
            return (self._state.get(run_id) or {}).get("state") == "running"

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._state.get(run_id)
            return dict(job) if job else None

    def submit(self, run_id: str, kind: str, by: str, work: Callable[[], Any]) -> dict[str, Any]:
        with self._lock:
            if (self._state.get(run_id) or {}).get("state") == "running":
                raise Busy(f"run {run_id} is still working on the last answer; wait for it to finish")
            job = {"kind": kind, "by": by, "state": "running", "message": None,
                   "started_at": self.clock().isoformat(timespec="seconds"), "ended_at": None}
            self._state[run_id] = job

        def run() -> None:
            state, message = "done", None
            try:
                work()
            except CommandRejected as exc:  # someone else answered between the check and the work
                state, message = "refused", str(exc)
            except Exception as exc:  # noqa: BLE001 - kept for the screen; the run itself stays at its checkpoint
                state, message = "failed", f"{type(exc).__name__}: {exc}"[:500]
            with self._lock:
                job.update(state=state, message=message, ended_at=self.clock().isoformat(timespec="seconds"))

        if self._pool is None:
            run()
        else:
            future: Future[None] = self._pool.submit(run)
            del future
        return dict(job)

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=False)
