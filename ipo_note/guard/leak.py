"""Leak guard: nothing private may reach the public repository.

Three scopes, from cheapest to most complete:

* ``worktree``: every file git would publish now (tracked plus untracked-but-not-ignored);
* ``staged``: the exact staged content (what a commit would record), for the pre-commit hook;
* ``history``: every file version in every commit, plus every commit message, for the pre-push hook.

Each file is checked for canary strings (bank values and names kept in a private list that never enters
the repository), forbidden paths and document types, secret patterns, and absolute local paths. Text inside
Office files and PDFs is extracted first, so a value cannot hide inside a sample document. Pictures cannot be
read, so they are listed for a person to check (they do not fail the check on their own).
"""

from __future__ import annotations

import io
import math
import re
import subprocess
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

FORBIDDEN_DIRS = ("data/", "private/", "runs/", "cache/", "logs/", "profiles/bank/", ".venv/", "node_modules/")
ROUTE_SOURCE = "web/src/app/"
DOCUMENT_TYPES = (".pdf", ".xlsx", ".xlsm", ".docx", ".pptx", ".csv")
LEGACY_BINARY = (".xls", ".doc", ".ppt", ".msg")
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico")
OFFICE_TYPES = (".docx", ".xlsx", ".xlsm", ".pptx")
MAX_FILE_BYTES = 5 * 1024 * 1024

SECRET_PATTERNS: dict[str, re.Pattern[str]] = {
    "aws access key id": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "aws secret key assignment": re.compile(r"aws_secret_access_key\s*[=:]\s*\S{20,}", re.IGNORECASE),
    "aws session token assignment": re.compile(r"aws_session_token\s*[=:]\s*\S{40,}", re.IGNORECASE),
    "aws account arn": re.compile(r"arn:aws[a-z-]*:[a-z0-9-]*:[a-z0-9-]*:\d{12}:"),
    "aws sign-in portal url": re.compile(r"\b[a-z0-9-]+\.awsapps\.com\b", re.IGNORECASE),
    "langsmith api key": re.compile(r"\blsv2_(?:pt|sk)_[0-9a-f]{20,}\b"),
    "private key block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"),
    "github token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    "ledger hmac key assignment": re.compile(r"IPO_NOTE_LEDGER_KEY\s*=\s*\S{16,}"),
    "local windows user path": re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"'<>]+", re.IGNORECASE),
}

# Attributes in Office XML that carry human-written text (sheet names, titles, authors, alt text).
_TEXT_ATTRIBUTES = re.compile(
    r"\b(?:[a-zA-Z]+:)?(?:name|title|descr|description|author|displayName|caption|tooltip|alt|text|creator|lastModifiedBy)"
    r"=\"([^\"]*)\""
)


@dataclass(frozen=True)
class Finding:
    path: str
    kind: str
    detail: str
    line: int | None = None
    blocking: bool = True

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        tag = "" if self.blocking else " (check by eye)"
        return f"[{self.kind}{tag}] {where}: {self.detail}"


def load_canaries(path: Path) -> list[str]:
    if not path.is_file():
        raise FileNotFoundError(f"canary list not found: {path}")
    canaries = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not canaries:
        raise ValueError("canary list is empty")
    return canaries


_RUN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")
RANDOM_RUN_MIN_LENGTH = 40
RANDOM_RUN_MIN_ENTROPY = 4.8  # bits per character: base64 hashes score 5.1 and up, names written as one word below 4.5


def in_random_run(text: str, start: int, end: int) -> bool:
    """True when a match sits inside a long, random-looking base64 run, such as a package-lock integrity hash.

    A short name turns up in such runs by chance (case is ignored), and a private value cannot hide in one: written
    into a hash or an encoding, it is no longer readable. Names written as one long word stay well below the entropy
    bar, so they are still caught."""
    a, b = start, end
    while a > 0 and text[a - 1] in _RUN_CHARS:
        a -= 1
    while b < len(text) and text[b] in _RUN_CHARS:
        b += 1
    run = text[a:b]
    if len(run) < RANDOM_RUN_MIN_LENGTH:
        return False
    counts = Counter(run)
    entropy = -sum(n / len(run) * math.log2(n / len(run)) for n in counts.values())
    return entropy >= RANDOM_RUN_MIN_ENTROPY


def canary_pattern(canary: str) -> re.Pattern[str]:
    escaped = re.escape(canary)
    if re.fullmatch(r"[\d,.]+", canary):
        return re.compile(rf"(?<![\d.]){escaped}(?![\d])")
    return re.compile(escaped, re.IGNORECASE)


# ----------------------------------------------------------------------------------------------- text


def office_text(data: bytes) -> str:
    """Visible text plus human-text attributes from every XML part (structural part names are skipped)."""
    parts: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if not name.endswith(".xml"):
                continue
            xml = zf.read(name).decode("utf-8", "replace")
            parts.append(re.sub(r"<[^>]+>", " ", xml))
            parts.extend(m.group(1) for m in _TEXT_ATTRIBUTES.finditer(xml))
    return "\n".join(parts)


def pdf_text(data: bytes) -> str:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        chunks = []
        for i in range(len(pdf)):
            page = pdf[i]
            textpage = page.get_textpage()
            chunks.append(textpage.get_text_bounded())
            textpage.close()
            page.close()
        return "\n".join(chunks)
    finally:
        pdf.close()


def searchable_text(name: str, data: bytes) -> str:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix in OFFICE_TYPES:
        return office_text(data)
    if suffix == ".pdf":
        return pdf_text(data)
    return data.decode("utf-8", "replace")


# ------------------------------------------------------------------------------------------- scanning


class LeakScanner:
    def __init__(self, canaries: Iterable[str]) -> None:
        self.canaries = [(c, canary_pattern(c)) for c in canaries]

    def scan_path(self, posix: str) -> list[Finding]:
        findings: list[Finding] = []
        lowered = posix.lower()
        # Next.js route source (web/src/app/.../runs/page.tsx) is code, not run data.
        route = lowered.startswith(ROUTE_SOURCE)
        if any(lowered.startswith(d) or (f"/{d}" in lowered and not (route and d == "runs/")) for d in FORBIDDEN_DIRS):
            return [Finding(posix, "forbidden path", "private or generated folder content must never be published")]
        name = PurePosixPath(lowered).name
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            return [Finding(posix, "forbidden file", "environment file with local settings or secrets")]
        if lowered.endswith(LEGACY_BINARY):
            findings.append(Finding(posix, "forbidden file", "legacy binary Office file cannot be inspected; convert or remove"))
        if lowered.endswith(DOCUMENT_TYPES) and not lowered.startswith("samples/"):
            findings.append(Finding(posix, "forbidden file", "documents may only be published under samples/"))
        for canary, pattern in self.canaries:
            if pattern.search(posix):
                findings.append(Finding(posix, "canary", f"file path contains private value '{canary}'"))
        return findings

    def scan_content(self, posix: str, data: bytes) -> list[Finding]:
        lowered = posix.lower()
        if lowered.endswith(IMAGE_TYPES):
            return [Finding(posix, "picture", "cannot be read automatically; confirm it shows demo data only", blocking=False)]
        findings: list[Finding] = []
        if len(data) > MAX_FILE_BYTES:
            findings.append(Finding(posix, "large file", f"{len(data)} bytes; confirm it is not a data file"))
        try:
            text = searchable_text(posix, data)
        except Exception as exc:  # noqa: BLE001 - an unreadable container is blocked, never assumed clean
            return findings + [Finding(posix, "unreadable", f"could not inspect: {type(exc).__name__}")]
        findings.extend(self.scan_text(posix, text))
        return findings

    def scan_text(self, label: str, text: str) -> list[Finding]:
        findings = []
        for canary, pattern in self.canaries:
            match = next((m for m in pattern.finditer(text) if not in_random_run(text, m.start(), m.end())), None)
            if match:
                line = text.count("\n", 0, match.start()) + 1
                findings.append(Finding(label, "canary", f"contains private value '{canary}'", line))
        for kind, pattern in SECRET_PATTERNS.items():
            match = pattern.search(text)
            if match:
                line = text.count("\n", 0, match.start()) + 1
                findings.append(Finding(label, "secret pattern", kind, line))
        return findings


def _git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    result = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, check=True)
    return result.stdout


def _split_z(raw: bytes) -> list[str]:
    return [p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p]


def worktree_files(repo: Path) -> list[str]:
    tracked = _split_z(_git(repo, "ls-files", "-z", "--cached"))
    untracked = _split_z(_git(repo, "ls-files", "-z", "--others", "--exclude-standard"))
    return sorted(set(tracked) | set(untracked))


def scan_worktree(repo: Path, scanner: LeakScanner) -> list[Finding]:
    findings: list[Finding] = []
    for rel in worktree_files(repo):
        posix = PurePosixPath(rel).as_posix()
        path_findings = scanner.scan_path(posix)
        findings.extend(path_findings)
        path = repo / rel
        if any(f.kind == "forbidden path" for f in path_findings) or not path.is_file():
            continue
        findings.extend(scanner.scan_content(posix, path.read_bytes()))
    return findings


def _cat_blobs(repo: Path, object_ids: list[str]) -> Iterator[tuple[str, bytes]]:
    """Read blobs through one `git cat-file --batch` process."""
    if not object_ids:
        return
    proc = subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proc.stdin is not None and proc.stdout is not None
    try:
        for oid in object_ids:
            proc.stdin.write(oid.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().decode().split()
            if len(header) < 3 or header[1] == "missing":
                continue
            size = int(header[2])
            body = proc.stdout.read(size)
            proc.stdout.read(1)  # trailing newline
            yield oid, body
    finally:
        proc.stdin.close()
        proc.wait()


def visible_private_paths(repo: Path) -> list[Finding]:
    """Brief rule 4: private folders must never show up in `git status`."""
    status = _git(repo, "status", "--porcelain", "-z", "--untracked-files=all").decode("utf-8", "surrogateescape")
    findings = []
    for item in (s for s in status.split("\0") if s):
        path = item[3:]
        if any(path.lower().startswith(d) for d in FORBIDDEN_DIRS):
            findings.append(Finding(path, "visible private path", "private folder is visible to git; fix .gitignore"))
    return findings


def scan_staged(repo: Path, scanner: LeakScanner) -> list[Finding]:
    entries = _split_z(_git(repo, "ls-files", "-z", "--stage"))
    by_oid: dict[str, list[str]] = {}
    findings: list[Finding] = []
    for entry in entries:
        meta, _, path = entry.partition("\t")
        mode, oid, _stage = meta.split()
        if mode == "160000":  # submodule pointer
            continue
        path_findings = scanner.scan_path(path)
        findings.extend(path_findings)
        if not any(f.kind == "forbidden path" for f in path_findings):
            by_oid.setdefault(oid, []).append(path)
    for oid, data in _cat_blobs(repo, list(by_oid)):
        for path in by_oid[oid]:
            findings.extend(scanner.scan_content(path, data))
    findings.extend(visible_private_paths(repo))
    return findings


def scan_history(repo: Path, scanner: LeakScanner) -> list[Finding]:
    """Every blob reachable from any ref, every path it was stored under, and every commit message."""
    findings: list[Finding] = []
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", "HEAD"], capture_output=True)
    if head.returncode != 0:
        return findings
    listing = _git(repo, "rev-list", "--all", "--objects").decode("utf-8", "surrogateescape").splitlines()
    paths_by_oid: dict[str, set[str]] = {}
    for line in listing:
        oid, _, path = line.partition(" ")
        if path:
            paths_by_oid.setdefault(oid, set()).add(path)
    if not paths_by_oid:
        return findings
    types = _git(repo, "cat-file", "--batch-check=%(objectname) %(objecttype)", data="\n".join(paths_by_oid).encode() + b"\n")
    blob_ids = [ln.split()[0] for ln in types.decode().splitlines() if ln.endswith(" blob")]
    seen_paths: set[str] = set()
    for oid in blob_ids:
        for path in paths_by_oid.get(oid, ()):
            if path not in seen_paths:
                seen_paths.add(path)
                findings.extend(
                    Finding(f"(history) {f.path}", f.kind, f.detail, f.line, f.blocking) for f in scanner.scan_path(path)
                )
    for oid, data in _cat_blobs(repo, blob_ids):
        for path in sorted(paths_by_oid.get(oid, ())):
            findings.extend(
                Finding(f"(history {oid[:8]}) {f.path}", f.kind, f.detail, f.line, f.blocking)
                for f in scanner.scan_content(path, data)
            )
    log = _git(repo, "log", "--all", "--format=%H%x00%B%x00").decode("utf-8", "replace").split("\0")
    for commit, message in zip(log[0::2], log[1::2]):
        findings.extend(
            Finding(f"(commit message {commit.strip()[:8]})", f.kind, f.detail, f.line) for f in scanner.scan_text("msg", message)
        )
    return findings


def check_gitignore(repo: Path) -> list[Finding]:
    required = [".env", "runs/", "cache/", "logs/", "profiles/bank/", "*.pdf", "*.xlsx", "*.docx", "*.pptx", "*.csv"]
    path = repo / ".gitignore"
    if not path.is_file():
        return [Finding(".gitignore", "gitignore", "missing")]
    lines = {ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()}
    return [Finding(".gitignore", "gitignore", f"missing rule {rule!r}") for rule in required if rule not in lines and f"/{rule}" not in lines]
