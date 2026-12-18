"""The audit trail: an append-only log in which every entry is bound to the one before it and signed.

What it gives, and what it does not (said plainly, because a bank will ask):

* Each entry holds the hash of the entry before it, so changing, inserting or removing any entry breaks the chain at
  that point and the check names the entry.
* Each entry is signed with a key (HMAC-SHA256) that is not in the log. Someone who can edit the file but does not have
  the key cannot rewrite the chain and make it look valid.
* A separate anchor file records the entry count and the latest hash, signed the same way. Removing entries from the
  end leaves a perfectly chained log, so only the anchor can reveal it.
* The log is tamper-EVIDENT, not tamper-proof. Whoever holds the key and the files can rewrite both. For a deployment
  the key belongs in a secrets manager (IPO_NOTE_LEDGER_KEY), and the head (`audit head`) should be copied somewhere
  the operators cannot write, such as a mailbox or a write-once bucket; `verify --expect` then checks the log against
  that copy, which also catches a roll-back of the log and the anchor together.

One entry per line (JSON Lines). The hash covers the entry's content and the previous hash; the signature covers the
position and the hash. A crash can leave at most one incomplete last line; the check reports it and nothing is
appended on top of it.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError, field_validator

from ipo_note.ingest.pii import mask
from ipo_note.records import IST, Frozen
from ipo_note.settings import Settings

GENESIS = "0" * 64
SCHEMA = 1
LOG_NAME = "audit.jsonl"
KEY_NAME = "ledger.key"
_HEX64 = r"^[0-9a-f]{64}$"
_RUN_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$"  # a run's id (RUN-20261217-3f9a2c71), or a result fingerprint
_BODY_KEYS = ("v", "seq", "at", "actor", "role", "action", "subject", "run", "item", "detail")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DETAIL_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
MAX_TEXT = 2000
MAX_DETAIL_KEYS = 30

Detail = str | int | bool | None


class LedgerError(RuntimeError):
    """The log cannot be read, written or trusted."""


class AuditAction(str, Enum):
    RUN_CREATED = "run_created"
    OUTPUT_EXPORTED = "output_exported"
    DOCUMENT_INGESTED = "document_ingested"
    DOCUMENT_CLASSIFIED = "document_classified"
    POLICY_CONFIRMED = "policy_confirmed"  # gate G0
    READING_ADOPTED = "reading_adopted"  # gate G0
    DECISION_RECORDED = "decision_recorded"  # a reviewer's conclusion on a rule left to judgement
    EXCEPTION_RESOLVED = "exception_resolved"  # gate G1
    NOTE_ADDED = "note_added"
    INPUT_ENTERED = "input_entered"  # a reviewer's entry at G1 (application, GMP, industry, board, ...)
    GATE_COMPLETED = "gate_completed"  # G0 or G1 closed by a person
    VERSION_RENDERED = "version_rendered"  # a set of files was produced for the committee
    RUN_FAILED = "run_failed"  # a stage stopped with an error; the run waits at its last checkpoint
    SIGNOFF_PREPARED = "signoff_prepared"  # gate G2
    SIGNOFF_CHECKED = "signoff_checked"
    SIGNOFF_APPROVED = "signoff_approved"
    SIGNOFF_REJECTED = "signoff_rejected"
    RUN_RESUMED = "run_resumed"  # a person carried a failed run on from its last checkpoint
    SIGNED_IN = "signed_in"
    SIGN_IN_REFUSED = "sign_in_refused"
    SIGNED_OUT = "signed_out"
    FILE_DOWNLOADED = "file_downloaded"  # a rendered file was taken from the app
    MODEL_CALL = "model_call"
    LEDGER_EXPORTED = "ledger_exported"


class AuditEntry(Frozen):
    v: int = SCHEMA
    seq: int = Field(ge=1)
    at: datetime
    actor: str = Field(min_length=2, max_length=200)
    role: str | None = Field(default=None, max_length=100)
    action: AuditAction
    subject: str = Field(min_length=1, max_length=200)
    run: str | None = Field(default=None, pattern=_RUN_ID, description="id or fingerprint of the run it concerns")
    item: str | None = Field(default=None, max_length=200, description="idempotency key for events taken from state")
    detail: dict[str, Detail] = Field(default_factory=dict)
    prev_hash: str = Field(pattern=_HEX64)
    hash: str = Field(pattern=_HEX64)
    mac: str = Field(pattern=_HEX64)

    @field_validator("at")
    @classmethod
    def _zoned(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("the time must carry a time zone")
        return value

    @field_validator("actor", "role", "subject", "item")
    @classmethod
    def _one_line(cls, value: str | None) -> str | None:
        if value is not None and _CONTROL.search(value):
            raise ValueError("text must be on one line, without control characters")
        return value


@dataclass(frozen=True)
class LedgerProblem:
    seq: int | None  # None for a problem with the log as a whole
    kind: str
    message: str
    benign: bool = False  # does not stop new entries (the anchor is one step behind after a crash)


@dataclass(frozen=True)
class LedgerReport:
    entries: int
    problems: tuple[LedgerProblem, ...]
    authenticated: bool  # the signatures were checked with the key
    head: str | None
    status: Mapping[int, str] = field(default_factory=dict)  # seq -> "ok" or the first problem found in that entry

    @property
    def intact(self) -> bool:
        return not any(not p.benign for p in self.problems)

    @property
    def ok(self) -> bool:
        """Intact and the signatures were checked: the only state in which the trail can be relied on."""
        return self.intact and self.authenticated

    def describe(self) -> str:
        fatal = [p for p in self.problems if not p.benign]
        if fatal:
            first = fatal[0]
            more = f" (and {len(fatal) - 1} more)" if len(fatal) > 1 else ""
            return f"audit trail FAILED its check: {first.message}{more}"
        if not self.authenticated:
            return (f"audit trail: {self.entries} entries chain correctly, but the signatures were NOT checked "
                    "because no key is available")
        return f"audit trail: {self.entries} entries, chain and signatures verified" + \
            (f", head {self.head[:12]}" if self.head else "")


# ------------------------------------------------------------------------------------------------ hashing


def _canonical(raw: Mapping[str, Any]) -> bytes:
    body = {k: raw.get(k) for k in _BODY_KEYS}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _digest(prev_hash: str, raw: Mapping[str, Any]) -> str:
    return hashlib.sha256(prev_hash.encode("ascii", "replace") + b"\n" + _canonical(raw)).hexdigest()


def _mac(key: bytes, seq: object, digest: object) -> str:
    return hmac.new(key, f"entry|{seq}|{digest}".encode(), hashlib.sha256).hexdigest()


def _anchor_mac(key: bytes, count: object, head: object) -> str:
    return hmac.new(key, f"anchor|{count}|{head}".encode(), hashlib.sha256).hexdigest()


def file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _clean_detail(detail: Mapping[str, object] | None) -> dict[str, Detail]:
    out: dict[str, Detail] = {}
    for key, value in (detail or {}).items():
        if not _DETAIL_KEY.match(key):
            raise LedgerError(f"detail key {key!r} must be lower-case words joined by underscores")
        if value is None or isinstance(value, (bool, int)):
            out[key] = value
        elif isinstance(value, str):
            text = mask(value)
            if len(text) > MAX_TEXT:
                raise LedgerError(f"detail {key!r} is {len(text)} characters; the limit is {MAX_TEXT}")
            out[key] = text
        else:
            raise LedgerError(f"detail {key!r} must be text, a number, true/false or empty, not {type(value).__name__}")
    if len(out) > MAX_DETAIL_KEYS:
        raise LedgerError(f"an entry may carry at most {MAX_DETAIL_KEYS} detail items")
    return out


# ---------------------------------------------------------------------------------------------- locking

_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


@contextmanager
def _locked(path: Path, timeout: float = 15.0) -> Iterator[None]:
    """One writer at a time across threads and processes: a thread lock plus an operating-system file lock."""
    name = str(path.resolve())
    with _THREAD_LOCKS_GUARD:
        thread_lock = _THREAD_LOCKS.setdefault(name, threading.Lock())
    if not thread_lock.acquire(timeout=timeout):
        raise LedgerError("the audit log is busy (another writer holds it)")
    handle = open(path.with_name(path.name + ".lock"), "a+b")  # noqa: SIM115 - closed in finally
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise LedgerError("the audit log is locked by another process") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()
        thread_lock.release()


# ------------------------------------------------------------------------------------------------- keys


def load_key(settings: Settings, *, create: bool = False) -> bytes | None:
    """The signing key: IPO_NOTE_LEDGER_KEY if set, else the key file beside the log (created on first use if asked).

    A key file next to the log protects against edits by anyone who cannot read it, and against slips; it does not
    protect against someone with the whole folder. A deployment sets the key from a secrets manager instead."""
    if settings.ledger_key:
        return settings.ledger_key.encode("utf-8")
    path = settings.ledger_dir / KEY_NAME
    if path.is_file():
        text = path.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{64}", text):
            raise LedgerError(f"{path.name} is not a 64-digit hexadecimal key; it was changed or damaged")
        return bytes.fromhex(text)
    if not create:
        return None
    try:
        with open(path, "x", encoding="ascii") as fh:
            fh.write(secrets.token_hex(32) + "\n")
    except FileExistsError:  # another process created it first
        return load_key(settings)
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - not every file system has modes
        pass
    return load_key(settings)


# ----------------------------------------------------------------------------------------------- ledger


@dataclass
class _Inspection:
    raws: list[dict[str, Any] | None] = field(default_factory=list)
    status: dict[int, str] = field(default_factory=dict)
    problems: list[LedgerProblem] = field(default_factory=list)
    head: str | None = None
    authenticated: bool = False
    anchor: dict[str, Any] | None = None

    def flag(self, seq: int | None, kind: str, message: str, *, benign: bool = False) -> None:
        self.problems.append(LedgerProblem(seq, kind, message, benign))
        if seq is not None and not benign:
            self.status.setdefault(seq, kind)


class Ledger:
    def __init__(self, path: Path, key: bytes | None, *, clock: Callable[[], datetime] | None = None):
        self.path = path
        self.key = key
        self.anchor_path = path.with_name(path.stem + ".anchor.json")
        self._clock = clock or (lambda: datetime.now(IST))

    @classmethod
    def open(cls, settings: Settings, *, create_key: bool = True,
             clock: Callable[[], datetime] | None = None) -> Ledger:
        key = load_key(settings, create=create_key)
        return cls(settings.ledger_dir / LOG_NAME, key, clock=clock)

    # ------------------------------------------------------------------------------------------ reading

    def _lines(self) -> tuple[list[bytes], bool]:
        if not self.path.is_file():
            return [], False
        data = self.path.read_bytes()
        if not data:
            return [], False
        lines = data.split(b"\n")
        incomplete = lines.pop() != b""  # whatever follows the last newline: nothing, or a line that was cut short
        return lines, incomplete

    def _read_anchor(self, ins: _Inspection) -> None:
        if not self.anchor_path.is_file():
            return
        try:
            ins.anchor = json.loads(self.anchor_path.read_text(encoding="utf-8"))
            if not isinstance(ins.anchor, dict):
                raise ValueError("not an object")
        except (ValueError, OSError):
            ins.anchor = None
            ins.flag(None, "anchor_invalid", "the anchor file cannot be read; it was damaged or replaced")

    def _inspect(self) -> _Inspection:
        ins = _Inspection(authenticated=self.key is not None)
        lines, incomplete = self._lines()
        expected_prev = GENESIS
        for index, line in enumerate(lines, start=1):
            raw = self._parse(ins, index, line)
            ins.raws.append(raw)
            if raw is None:
                continue
            seq, declared_prev, declared_hash = raw.get("seq"), raw.get("prev_hash"), raw.get("hash")
            if seq != index:
                ins.flag(index, "bad_seq", f"entry {index} is numbered {seq}: an entry was removed, added or moved")
            if declared_prev != expected_prev:
                ins.flag(index, "chain_broken", f"entry {index} does not follow the entry before it: "
                                                "something between them was removed, added or changed")
            if not isinstance(declared_prev, str) or declared_hash != _digest(declared_prev, raw):
                ins.flag(index, "hash_mismatch", f"entry {index} was changed after it was written "
                                                 "(its content no longer matches its hash)")
            if self.key is not None and not hmac.compare_digest(
                    str(raw.get("mac", "")), _mac(self.key, seq, declared_hash)):
                ins.flag(index, "mac_invalid", f"entry {index} carries a signature that does not verify: it was "
                                               "written or rewritten by someone without the key, or the key is wrong")
            if isinstance(declared_hash, str) and re.fullmatch(_HEX64, declared_hash):
                expected_prev = declared_hash
            ins.status.setdefault(index, "ok")
        if incomplete:
            n = len(lines) + 1
            ins.flag(n, "incomplete_last_line", f"the last line of the log is incomplete (entry {n}); the program "
                                                "stopped while writing it")
        ins.head = expected_prev if lines else None
        self._check_anchor(ins, len(lines))
        return ins

    @staticmethod
    def _parse(ins: _Inspection, index: int, line: bytes) -> dict[str, Any] | None:
        if not line.strip():
            ins.flag(index, "blank_line", f"line {index} of the log is empty")
            return None
        try:
            raw = json.loads(line.decode("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("not an object")
        except (UnicodeDecodeError, ValueError):
            ins.flag(index, "bad_json", f"line {index} of the log is not a readable entry")
            return None
        try:
            AuditEntry.model_validate(raw)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            ins.flag(index, "bad_entry", f"entry {index} is malformed ({where}: {first['msg']})")
        return raw

    def _check_anchor(self, ins: _Inspection, n: int) -> None:
        self._read_anchor(ins)
        anchor = ins.anchor
        if anchor is None:
            if n > 0 and not any(p.kind == "anchor_invalid" for p in ins.problems):
                ins.flag(None, "anchor_missing", "the anchor file is missing, so removal of entries from the end of "
                                                 "the log cannot be ruled out")
            return
        count, head = anchor.get("count"), anchor.get("head")
        if self.key is not None and not hmac.compare_digest(str(anchor.get("mac", "")),
                                                            _anchor_mac(self.key, count, head)):
            ins.flag(None, "anchor_invalid", "the anchor's signature does not verify: it was changed, or the key is "
                                             "wrong")
            return
        if not isinstance(count, int) or count < 0:
            ins.flag(None, "anchor_invalid", "the anchor does not hold an entry count")
            return
        if count > n and not self.path.exists():
            ins.flag(None, "log_missing", "the log file is missing but its anchor records "
                                          f"{count} entr{'y' if count == 1 else 'ies'}")
        elif count > n:
            ins.flag(None, "truncated", f"the log has {n} entries but the anchor says {count}: "
                                        f"{count - n} entr{'y' if count - n == 1 else 'ies'} removed from the end")
        elif count == n:
            if n and head != ins.head:
                ins.flag(None, "anchor_mismatch", "the last entry is not the one the anchor recorded: the end of the "
                                                  "log was rewritten")
        else:
            at_count = ins.raws[count - 1] if count >= 1 else None
            if count == 0 or (at_count is not None and at_count.get("hash") == head):
                ins.flag(None, "anchor_behind", f"the anchor is {n - count} entr{'y' if n - count == 1 else 'ies'} "
                                                "behind the log (a program stopped between writing the two); the "
                                                "next entry will bring it up to date", benign=True)
            else:
                ins.flag(None, "anchor_mismatch", "the anchor does not match the log at the entry it names")

    # ------------------------------------------------------------------------------------------- queries

    def entries(self) -> list[AuditEntry]:
        """The entries as written. Nothing is verified here; use verify() before relying on them."""
        out = []
        for raw in self._inspect().raws:
            if raw is not None:
                try:
                    out.append(AuditEntry.model_validate(raw))
                except ValidationError:
                    continue
        return out

    def verify(self, *, expect: tuple[int, str] | None = None) -> LedgerReport:
        """Check the chain, the signatures and the anchor. expect=(count, hash) is a head copied somewhere else: the
        log must contain that entry with that hash, which also catches a roll-back of log and anchor together."""
        ins = self._inspect()
        if expect is not None:
            count, digest = expect
            raw = ins.raws[count - 1] if 1 <= count <= len(ins.raws) else None
            if raw is None or raw.get("hash") != digest:
                ins.flag(None, "expectation_failed", f"the log does not contain entry {count} with hash "
                                                     f"{digest[:12]}: it was rolled back or rewritten since that copy")
        return LedgerReport(len(ins.raws), tuple(ins.problems), ins.authenticated, ins.head, dict(ins.status))

    def has_item(self, item_id: str) -> bool:
        return any(raw is not None and raw.get("item") == item_id for raw in self._inspect().raws)

    # ------------------------------------------------------------------------------------------ writing

    def append(self, *, actor: str, action: AuditAction, subject: str, role: str | None = None,
               run: str | None = None, item: str | None = None,
               detail: Mapping[str, object] | None = None) -> AuditEntry:
        entry = self._append(actor=actor, action=action, subject=subject, role=role, run=run, item=item,
                             detail=detail, once=False)
        assert entry is not None
        return entry

    def append_once(self, item: str, *, actor: str, action: AuditAction, subject: str, role: str | None = None,
                    run: str | None = None, detail: Mapping[str, object] | None = None) -> AuditEntry | None:
        """Record an event taken from saved state exactly once, however often the state is replayed."""
        return self._append(actor=actor, action=action, subject=subject, role=role, run=run, item=item,
                            detail=detail, once=True)

    def _append(self, *, actor: str, action: AuditAction, subject: str, role: str | None, run: str | None,
                item: str | None, detail: Mapping[str, object] | None, once: bool) -> AuditEntry | None:
        if self.key is None:
            raise LedgerError("no signing key: set IPO_NOTE_LEDGER_KEY or let the program create the key file")
        clean = _clean_detail(detail)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _locked(self.path):
            ins = self._inspect()
            fatal = [p for p in ins.problems if not p.benign]
            if fatal:
                raise LedgerError("refusing to add to an audit trail that fails its check: " + fatal[0].message)
            if once and item is not None and any(r is not None and r.get("item") == item for r in ins.raws):
                return None
            seq = len(ins.raws) + 1
            prev = ins.head or GENESIS
            raw: dict[str, Any] = {
                "v": SCHEMA, "seq": seq, "at": self._clock().isoformat(timespec="microseconds"), "actor": actor,
                "role": role, "action": action.value, "subject": subject, "run": run, "item": item, "detail": clean,
            }
            digest = _digest(prev, raw)
            raw.update(prev_hash=prev, hash=digest, mac=_mac(self.key, seq, digest))
            entry = AuditEntry.model_validate(raw)  # refuses anything the check would later call malformed
            line = (json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            with open(self.path, "ab") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
            self._write_anchor(seq, digest)
            return entry

    def _write_anchor(self, count: int, head: str) -> None:
        assert self.key is not None
        body = {"v": SCHEMA, "count": count, "head": head, "at": self._clock().isoformat(timespec="seconds"),
                "mac": _anchor_mac(self.key, count, head)}
        tmp = self.anchor_path.with_name(self.anchor_path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(body, sort_keys=True))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.anchor_path)

    # ------------------------------------------------------------------------------------------- export

    def export_csv(self, target: Path, *, actor: str = "system") -> LedgerReport:
        """Write the trail for a reader or an auditor. Each row says whether it passed the check; the export is itself
        recorded when the trail is intact. Cells are made safe to open in a spreadsheet."""
        report = self.verify()
        rows = [raw for raw in self._inspect().raws]
        header = ["seq", "at", "actor", "role", "action", "subject", "run", "item", "detail", "prev_hash", "hash",
                  "mac", "check"]
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(header)
        for index, raw in enumerate(rows, start=1):
            if raw is None:
                writer.writerow([index] + [""] * 11 + [report.status.get(index, "unreadable")])
                continue
            writer.writerow([_safe_cell(v) for v in (
                raw.get("seq"), raw.get("at"), raw.get("actor"), raw.get("role"), raw.get("action"),
                raw.get("subject"), raw.get("run"), raw.get("item"),
                json.dumps(raw.get("detail", {}), ensure_ascii=False, sort_keys=True),
                raw.get("prev_hash"), raw.get("hash"), raw.get("mac"), report.status.get(index, "ok"))])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8"))  # BOM: Excel reads the rupee sign
        if report.intact and self.key is not None:
            self.append(actor=actor, action=AuditAction.LEDGER_EXPORTED, subject=target.name,
                        detail={"rows": len(rows), "head": report.head, "sha256": file_digest(target)})
        return report


def _safe_cell(value: object) -> str:
    """Text that a spreadsheet would run as a formula is prefixed, so an entry can never execute when opened."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text
