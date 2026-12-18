"""A content-addressed store: what a run keeps is named by the SHA-256 of its bytes.

The graph's saved state holds hashes, not documents. The registry, the fields read from the documents and the manifest
of each rendered bundle live here, so a checkpoint stays small, carries nothing a trace could leak, and can be checked:
a blob is verified against its own name every time it is read, and the same bytes are never stored twice.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

_SHA = re.compile(r"^[0-9a-f]{64}$")


class StoreError(RuntimeError):
    """A blob is missing or is not what its name says."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> bytes:
    """The same value always gives the same bytes, so the same content always gets the same name."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class ContentStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, sha: str) -> Path:
        if not _SHA.match(sha):
            raise StoreError(f"{sha!r} is not a SHA-256 name")
        return self.root / sha[:2] / sha

    def has(self, sha: str) -> bool:
        return self._path(sha).is_file()

    def put(self, data: bytes) -> str:
        sha = digest(data)
        path = self._path(sha)
        if path.is_file():
            return sha
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            with os.fdopen(handle, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(name, path)  # a crash leaves a temporary file, never a half-written blob
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
        return sha

    def put_json(self, obj: Any) -> str:
        return self.put(canonical_json(obj))

    def get(self, sha: str) -> bytes:
        path = self._path(sha)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise StoreError(f"blob {sha[:12]} is not in the store") from None
        if digest(data) != sha:
            raise StoreError(f"blob {sha[:12]} does not match its name: the store was changed outside the program")
        return data

    def get_json(self, sha: str) -> Any:
        return json.loads(self.get(sha).decode("utf-8"))
