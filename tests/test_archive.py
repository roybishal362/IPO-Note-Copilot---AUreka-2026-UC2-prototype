import hashlib
import stat
import zipfile
from pathlib import Path

import pytest

from ipo_note.ingest.archive import UnsafeArchiveError, safe_extract
from helpers import zip_bytes


def _write(tmp_path: Path, members, **kwargs) -> Path:
    path = tmp_path / "pack.zip"
    path.write_bytes(zip_bytes(members, **kwargs))
    return path


def test_normal_archive_extracts_with_checksums(tmp_path):
    archive = _write(tmp_path, [("docs/a.txt", b"alpha"), ("b.txt", b"beta")])
    out = safe_extract(archive, tmp_path / "out")
    assert {m.relative_path for m in out} == {"docs/a.txt", "b.txt"}
    a = next(m for m in out if m.relative_path == "docs/a.txt")
    assert a.sha256 == hashlib.sha256(b"alpha").hexdigest() and a.size_bytes == 5
    assert (tmp_path / "out" / "docs" / "a.txt").read_bytes() == b"alpha"


@pytest.mark.parametrize(
    "name",
    ["../evil.txt", "docs/../../evil.txt", "/abs.txt", "C:/win.txt", "C:\\win.txt", "CON.txt", "docs/aux", "bad|name.txt", "trailing. "],
)
def test_unsafe_names_are_refused(tmp_path, name):
    archive = _write(tmp_path, [(name, b"x")])
    with pytest.raises(UnsafeArchiveError):
        safe_extract(archive, tmp_path / "out")
    assert not any((tmp_path / "out").rglob("*")) if (tmp_path / "out").exists() else True
    assert not (tmp_path / "evil.txt").exists()


def test_case_insensitive_duplicates_are_refused(tmp_path):
    archive = _write(tmp_path, [("Report.pdf", b"1"), ("report.PDF", b"2")])
    with pytest.raises(UnsafeArchiveError, match="duplicate"):
        safe_extract(archive, tmp_path / "out")


def test_symlink_member_is_refused(tmp_path):
    path = tmp_path / "link.zip"
    with zipfile.ZipFile(path, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(UnsafeArchiveError, match="link"):
        safe_extract(path, tmp_path / "out")


def test_encrypted_member_is_refused(tmp_path):
    # zipfile cannot write encrypted members, so set the "encrypted" flag bit in both headers by hand.
    raw = bytearray(zip_bytes([("secret.txt", b"data")], compression=zipfile.ZIP_STORED))
    local = raw.index(b"PK\x03\x04")
    central = raw.index(b"PK\x01\x02")
    raw[local + 6] |= 0x1
    raw[central + 8] |= 0x1
    path = tmp_path / "enc.zip"
    path.write_bytes(bytes(raw))
    with pytest.raises(UnsafeArchiveError, match="encrypted"):
        safe_extract(path, tmp_path / "out")


def test_compression_bomb_is_refused(tmp_path):
    archive = _write(tmp_path, [("zeros.bin", b"\0" * (8 * 1024 * 1024))])
    with pytest.raises(UnsafeArchiveError, match="ratio"):
        safe_extract(archive, tmp_path / "out")


def test_size_and_count_limits(tmp_path):
    archive = _write(tmp_path, [(f"f{i}.txt", b"x") for i in range(5)])
    with pytest.raises(UnsafeArchiveError, match="members"):
        safe_extract(archive, tmp_path / "a", max_members=4)
    big = _write(tmp_path, [("big.bin", bytes(range(256)) * 64)], compression=zipfile.ZIP_STORED)
    with pytest.raises(UnsafeArchiveError, match="too large"):
        safe_extract(big, tmp_path / "b", max_member_bytes=1000)
    with pytest.raises(UnsafeArchiveError, match="total size"):
        safe_extract(big, tmp_path / "c", max_total_bytes=1000)


def test_destination_must_be_empty(tmp_path):
    archive = _write(tmp_path, [("a.txt", b"a")])
    target = tmp_path / "out"
    target.mkdir()
    (target / "existing.txt").write_text("keep")
    with pytest.raises(UnsafeArchiveError, match="not empty"):
        safe_extract(archive, target)
    assert (target / "existing.txt").read_text() == "keep"
