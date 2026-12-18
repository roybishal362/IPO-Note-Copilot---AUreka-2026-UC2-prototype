"""Safe intake of a document pack delivered as a zip file.

A bank receives packs from outside parties, so the archive is treated as hostile: no member may escape the
destination folder, links are refused, sizes are enforced while writing (never trusted from the header),
and highly compressed members (zip bombs) are rejected.
"""

from __future__ import annotations

import hashlib
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
_CHUNK = 1024 * 1024


class UnsafeArchiveError(ValueError):
    """The archive contains something that could escape or exhaust the destination."""


@dataclass(frozen=True)
class ExtractedMember:
    relative_path: str
    size_bytes: int
    sha256: str


def _safe_relative(name: str) -> PurePosixPath:
    normalised = name.replace("\\", "/")
    if normalised.startswith("/") or (len(normalised) > 1 and normalised[1] == ":"):
        raise UnsafeArchiveError(f"absolute path in archive: {name!r}")
    parts = [p for p in normalised.split("/") if p not in ("", ".")]
    if not parts:
        raise UnsafeArchiveError(f"empty path in archive: {name!r}")
    for part in parts:
        if part == "..":
            raise UnsafeArchiveError(f"path traversal in archive: {name!r}")
        if part.endswith((" ", ".")) or any(ch in part for ch in '<>:"|?*') or any(ord(ch) < 32 for ch in part):
            raise UnsafeArchiveError(f"invalid file name in archive: {name!r}")
        if part.split(".")[0].lower() in _WINDOWS_RESERVED:
            raise UnsafeArchiveError(f"reserved device name in archive: {name!r}")
    return PurePosixPath(*parts)


def _is_link(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def safe_extract(
    archive: Path,
    destination: Path,
    *,
    max_members: int = 2000,
    max_total_bytes: int = 2 * 1024**3,
    max_member_bytes: int = 500 * 1024**2,
    max_ratio: float = 200.0,
) -> list[ExtractedMember]:
    """Extract ``archive`` into an empty ``destination`` and return what was written, with SHA-256."""
    destination = destination.resolve()
    if destination.exists() and any(destination.iterdir()):
        raise UnsafeArchiveError(f"destination is not empty: {destination}")
    destination.mkdir(parents=True, exist_ok=True)

    written: list[ExtractedMember] = []
    total = 0
    with zipfile.ZipFile(archive) as zf:
        members = zf.infolist()
        if len(members) > max_members:
            raise UnsafeArchiveError(f"archive has {len(members)} members; limit is {max_members}")
        planned: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        for info in members:
            if info.flag_bits & 0x1:
                raise UnsafeArchiveError(f"encrypted member: {info.filename!r}")
            if _is_link(info):
                raise UnsafeArchiveError(f"link in archive: {info.filename!r}")
            rel = _safe_relative(info.filename)
            if info.is_dir():
                continue
            if info.compress_size and info.file_size / info.compress_size > max_ratio and info.file_size > _CHUNK:
                raise UnsafeArchiveError(f"suspicious compression ratio for {info.filename!r}")
            planned.append((info, rel))

        seen: set[str] = set()
        for info, rel in planned:
            key = str(rel).lower()
            if key in seen:
                raise UnsafeArchiveError(f"duplicate member (case-insensitive): {info.filename!r}")
            seen.add(key)
            target = destination.joinpath(*rel.parts)
            if destination not in target.resolve().parents:
                raise UnsafeArchiveError(f"member escapes destination: {info.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            size = 0
            with zf.open(info) as src, open(target, "xb") as dst:
                while chunk := src.read(_CHUNK):
                    size += len(chunk)
                    total += len(chunk)
                    if size > max_member_bytes:
                        raise UnsafeArchiveError(f"member too large: {info.filename!r}")
                    if total > max_total_bytes:
                        raise UnsafeArchiveError("archive expands beyond the total size limit")
                    digest.update(chunk)
                    dst.write(chunk)
            written.append(ExtractedMember(relative_path=str(rel), size_bytes=size, sha256=digest.hexdigest()))
    return written


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
