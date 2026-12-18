"""What the graph needs from outside itself: the profile, the stages that read documents and write files, the content
store, the audit trail and the clock.

The stages are plain functions held in one place so a test (or a later version that adds a model) can replace one
without touching the graph. The defaults are the real ones.
"""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from ipo_note.audit.ledger import AuditAction, AuditEntry, Ledger, LedgerReport, file_digest
from ipo_note.config.loader import ProfileConfig
from ipo_note.graph.commands import reviewer_from_json, snapshots_from_json
from ipo_note.graph.state import Event
from ipo_note.graph.store import ContentStore, canonical_json, digest
from ipo_note.ingest.registry import DocumentRegistry
from ipo_note.llm.narrate import NarrateOutcome, default_narrate
from ipo_note.llm.types import AIChecks, Narrative
from ipo_note.pipeline import RunRequest, RunResult, RunState, assemble, extract_pack
from ipo_note.reconcile.reference import ReferenceSet, load_reference_set
from ipo_note.records import DocType, DocumentRecord, ExtractedFieldRecord, now_ist
from ipo_note.render.bundle import RenderedBundle, render_bundle
from ipo_note.render.note import AuditStamp
from ipo_note.settings import Settings
from ipo_note.verify.facts import DocumentFields

IngestFn = Callable[[Path, Path, Path], list[DocumentRecord]]  # pack, cache folder, working folder
ExtractFn = Callable[[Sequence[DocumentRecord], Path, Path], tuple[list[DocumentFields], dict[str, list[str]]]]
ReferenceFn = Callable[[Sequence[DocumentRecord], Path, Path], ReferenceSet | None]
RenderFn = Callable[[RunResult, Path, bool, AuditStamp | None], RenderedBundle]  # result, folder, office, trail


class BundleChanged(RuntimeError):
    """A file that was rendered for the committee is not the file on disk now."""


def ingest_pack(pack: Path, cache_dir: Path, work_dir: Path) -> list[DocumentRecord]:
    registry = DocumentRegistry(work_dir / "registry.json")
    registry.ingest_folder(pack, cache_dir / "pages")
    registry.save()
    return registry.records


def read_reference(profile: ProfileConfig) -> ReferenceFn:
    """The bank's own working, note and deck, read by code on this machine only, when the profile can compare them."""

    def run(records: Sequence[DocumentRecord], pack: Path, cache_dir: Path) -> ReferenceSet | None:
        if profile.reference is None:
            return None
        found = load_reference_set(records, pack, cache_dir)
        return None if found.empty else found

    return run


@dataclass
class Stages:
    ingest: IngestFn
    extract: ExtractFn
    reference: ReferenceFn
    render: RenderFn

    @classmethod
    def default(cls, profile: ProfileConfig) -> Stages:
        return cls(ingest=ingest_pack, extract=extract_pack, reference=read_reference(profile),
                   render=lambda result, folder, office, trail: render_bundle(result, folder, office=office,
                                                                              trail=trail))


def fields_to_json(documents: Sequence[DocumentFields]) -> dict[str, dict[str, Any]]:
    return {d.doc_id: {k: v.model_dump(mode="json") for k, v in sorted(d.records.items())}
            for d in sorted(documents, key=lambda d: d.doc_id)}


def fields_from_json(raw: Mapping[str, Mapping[str, Any]], types: Mapping[str, DocType]) -> list[DocumentFields]:
    return [DocumentFields(doc_id, types[doc_id], {k: ExtractedFieldRecord.model_validate(v) for k, v in records.items()})
            for doc_id, records in raw.items() if doc_id in types]


def registry_to_json(records: Iterable[DocumentRecord]) -> list[dict[str, Any]]:
    return [r.model_dump(mode="json") for r in sorted(records, key=lambda r: r.doc_id)]


def new_run_id(at: datetime) -> str:
    return f"RUN-{at:%Y%m%d}-{secrets.token_hex(4)}"


class Runtime:
    def __init__(self, settings: Settings, profile: ProfileConfig, *, stages: Stages | None = None,
                 clock: Callable[[], datetime] = now_ist, office: bool = True, ledger: Ledger | None = None,
                 new_id: Callable[[datetime], str] = new_run_id, cache_size: int = 6,
                 narrator: Callable[[RunResult, str, Mapping[str, Any] | None], NarrateOutcome] | None = None) -> None:
        self.settings = settings
        self.profile = profile
        self.stages = stages or Stages.default(profile)
        self.clock = clock
        self.office = office
        self.new_id = new_id
        self.root = settings.output_root / "graph"
        settings.assert_safe_output(self.root / "checkpoints.sqlite")
        self.root.mkdir(parents=True, exist_ok=True)
        self.store = ContentStore(self.root / "store")
        self._ledger = ledger
        self._cache: OrderedDict[str, RunResult] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.RLock()
        self._reference: dict[str, ReferenceSet | None] = {}
        self._narrator = narrator

    # ------------------------------------------------------------------------------------------ the model step

    def narrate(self, result: RunResult, run_id: str, previous: Mapping[str, Any] | None) -> NarrateOutcome:
        """Ask the narrator for the note's summary. Never raises: a failure is an outcome the step records."""
        try:
            if self._narrator is not None:
                return self._narrator(result, run_id, previous)
            return default_narrate(self.settings, self.profile, self.root / "spend.jsonl", result, run_id, previous)
        except Exception as exc:  # noqa: BLE001 - the note falls back to quoted text; the reason goes on the timeline
            return NarrateOutcome(None, "failed", f"the narrate step failed ({type(exc).__name__})")

    @staticmethod
    def with_narrative(result: RunResult, values: Mapping[str, Any]) -> RunResult:
        """The result as the note prints it: with the run's checked summary, when it was drafted for these facts."""
        raw = values.get("narrative")
        checked = values.get("ai_checks")
        checks = AIChecks.model_validate(checked) if checked and checked["fingerprint"] == result.fingerprint else None
        return replace(result, narrative=Narrative(**raw) if raw else None, ai_checks=checks)

    # ------------------------------------------------------------------------------------------ places

    @property
    def db_path(self) -> Path:
        return self.root / "checkpoints.sqlite"

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / run_id

    def version_dir(self, run_id: str, version: int) -> Path:
        return self.run_dir(run_id) / f"v{version}"

    # ------------------------------------------------------------------------------------------ the store

    def put_registry(self, records: Iterable[DocumentRecord]) -> str:
        return self.store.put_json(registry_to_json(records))

    def records(self, values: Mapping[str, Any]) -> list[DocumentRecord]:
        return [DocumentRecord.model_validate(item) for item in self.store.get_json(values["registry_sha"])]

    def documents(self, values: Mapping[str, Any], records: Sequence[DocumentRecord]) -> list[DocumentFields]:
        sha = values.get("fields_sha")
        if sha is None:
            return []
        return fields_from_json(self.store.get_json(sha), {r.doc_id: r.doc_type for r in records})

    def problems(self, values: Mapping[str, Any]) -> dict[str, list[str]]:
        sha = values.get("problems_sha")
        return {} if sha is None else dict(self.store.get_json(sha))

    def reference(self, values: Mapping[str, Any], records: Sequence[DocumentRecord]) -> ReferenceSet | None:
        key = f"{values['registry_sha']}|{values.get('pack_root')}"
        if key not in self._reference:
            self._reference[key] = self.stages.reference(records, Path(values["pack_root"]), self.settings.cache_root)
        return self._reference[key]

    # ------------------------------------------------------------------------------------------ the result

    def result_key(self, values: Mapping[str, Any]) -> str:
        parts = [self.profile.fingerprint, values.get("registry_sha"), values.get("fields_sha"),
                 values.get("problems_sha"), values.get("run_time"), values.get("board"), values.get("reviewer"),
                 values.get("snapshots"), values.get("run_state")]
        return digest(canonical_json(parts))

    def result(self, values: Mapping[str, Any]) -> RunResult:
        """The run worked out from what the store holds and what people have decided. The same inputs give the same
        result (requirement R23), so it is computed on demand and kept only as a cache."""
        key = self.result_key(values)
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit
        records = self.records(values)
        request = RunRequest(
            reviewer=reviewer_from_json(values.get("reviewer") or {}),
            state=RunState.model_validate(values.get("run_state") or {}),
            board=values.get("board"),
            snapshots=snapshots_from_json(values.get("snapshots") or {}),
            run_time=datetime.fromisoformat(values["run_time"]))
        result = assemble(self.documents(values, records), self.profile, request, records=records,
                          problems=self.problems(values), reference=self.reference(values, records))
        with self._lock:
            self._cache[key] = result
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return result

    # ------------------------------------------------------------------------------------------ the trail

    def ledger(self) -> Ledger:
        if self._ledger is None:
            self._ledger = Ledger.open(self.settings)
        return self._ledger

    def ledger_report(self) -> LedgerReport:
        return self.ledger().verify()

    def record(self, run_id: str, actor: str, events: Iterable[Event], *, token: str) -> list[AuditEntry]:
        """Write the events once each. The same answer replayed after a crash adds nothing."""
        added: list[AuditEntry] = []
        ledger = self.ledger()
        for event in events:
            item = f"{run_id}:{digest(f'{token}|{event.key}'.encode())[:40]}"
            entry = ledger.append_once(item, actor=actor, action=event.action, subject=event.subject, role=event.role,
                                       run=run_id, detail=event.detail)
            if entry is not None:
                added.append(entry)
        return added

    def record_failure(self, run_id: str, stage: str, error: str) -> None:
        self.ledger().append(actor="system", action=AuditAction.RUN_FAILED, subject=stage, role="system", run=run_id,
                             detail={"stage": stage, "error": error[:500]})

    # ------------------------------------------------------------------------------------------ the bundle

    def make_bundle(self, version: int, files: Sequence[Path], result: RunResult,
                    trail: AuditStamp | None = None) -> dict[str, Any]:
        entries = [{"name": p.name, "sha256": file_digest(p), "bytes": p.stat().st_size}
                   for p in sorted(files, key=lambda p: p.name)]
        sha = digest(canonical_json([[e["name"], e["sha256"]] for e in entries]))
        s = result.exception_summary
        bundle: dict[str, Any] = {
            "version": version, "sha256": sha, "files": entries, "fingerprint": result.fingerprint,
            "rendered_at": self.clock().isoformat(timespec="seconds"), "can_approve": s.can_approve,
            "open_critical": len(s.blocking), "open_findings": s.open, "headline": s.headline,
            "policy_outcome": result.compliance.summary.outcome, "board": result.board,
            "trail": None if trail is None else {"entries": trail.entries, "head": trail.head, "intact": trail.intact,
                                                 "problem": trail.problem}}
        self.store.put_json(bundle)
        return bundle

    def verify_bundle(self, run_id: str, bundle: Mapping[str, Any]) -> None:
        """The files the checker looked at are the files the approver approves: each is hashed again."""
        folder = self.version_dir(run_id, int(bundle["version"]))
        for entry in bundle["files"]:
            path = folder / entry["name"]
            if not path.is_file():
                raise BundleChanged(f"{entry['name']} is no longer in the run's folder")
            if file_digest(path) != entry["sha256"]:
                raise BundleChanged(f"{entry['name']} has changed since it was rendered")
