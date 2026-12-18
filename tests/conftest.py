from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
sys.path.insert(0, str(TESTS))  # lets tests import helpers and fixtures_text


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """An empty git repository with this project's .gitignore and a local test identity."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for key, value in (("user.name", "Test Runner"), ("user.email", "test@example.invalid"), ("commit.gpgsign", "false")):
        subprocess.run(["git", "-C", str(repo), "config", key, value], check=True)
    shutil.copy(REPO / ".gitignore", repo / ".gitignore")
    return repo


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture(scope="session")
def private_settings():
    """Settings from the local .env; tests that need the private data pack skip on a fresh clone."""
    from ipo_note.settings import load_settings

    try:
        settings = load_settings()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"settings unavailable: {exc}")
    if settings.private_root is None or not (settings.private_root / "pack").is_dir():
        pytest.skip("private data root not available on this machine")
    return settings


@pytest.fixture(scope="session")
def private_pack(private_settings) -> Path:
    folders = [p for p in (private_settings.private_root / "pack").iterdir() if p.is_dir()]
    if len(folders) != 1:
        pytest.skip("private pack folder not unpacked")
    return folders[0]
