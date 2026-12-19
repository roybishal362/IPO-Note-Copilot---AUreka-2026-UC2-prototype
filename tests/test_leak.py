"""Leak guard on throw-away repositories. Canaries here are demo values, never the private list."""

from pathlib import Path

import pytest

from conftest import git
from helpers import PdfPage, write_docx, write_pdf, write_xlsx
from ipo_note.guard.leak import LeakScanner, check_gitignore, scan_history, scan_staged, scan_worktree

CANARIES = ["4,321.09", "4321.09", "Demo Secret Holdings", "Sheet2"]


@pytest.fixture
def scanner() -> LeakScanner:
    return LeakScanner(CANARIES)


def blocking(findings):
    return [f for f in findings if f.blocking]


def test_clean_repository_passes(git_repo, scanner):
    (git_repo / "README.md").write_text("Public demo of the IPO note copilot.\n", encoding="utf-8")
    assert blocking(scan_worktree(git_repo, scanner)) == []
    assert check_gitignore(git_repo) == []


def test_canary_in_untracked_file_blocks(git_repo, scanner):
    (git_repo / "notes.md").write_text("headroom 4,321.09 crore\n", encoding="utf-8")
    found = blocking(scan_worktree(git_repo, scanner))
    assert [(f.path, f.kind, f.line) for f in found] == [("notes.md", "canary", 1)]


def test_number_canary_respects_digit_boundaries(git_repo, scanner):
    (git_repo / "ok.md").write_text("values 14,321.09 and 4,321.095 are different numbers\n", encoding="utf-8")
    assert blocking(scan_worktree(git_repo, scanner)) == []


def test_ignored_private_folders_are_not_scanned_but_visible_ones_block(git_repo, scanner):
    (git_repo / "runs").mkdir()
    (git_repo / "runs" / "out.txt").write_text("4,321.09", encoding="utf-8")  # ignored by .gitignore
    assert blocking(scan_worktree(git_repo, scanner)) == []
    (git_repo / ".gitignore").write_text("", encoding="utf-8")  # someone breaks the ignore file
    found = blocking(scan_worktree(git_repo, scanner))
    assert any(f.kind == "forbidden path" for f in found)
    assert check_gitignore(git_repo)


def test_canary_inside_sample_documents_blocks(git_repo, scanner):
    samples = git_repo / "samples"
    samples.mkdir()
    write_docx(samples / "note.docx", ["Exposure to Demo Secret Holdings is within limits."])
    write_pdf(samples / "note.pdf", [PdfPage(lines=["Headroom 4321.09"])])
    (git_repo / ".gitignore").write_text((git_repo / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")
    found = blocking(scan_worktree(git_repo, scanner))
    paths = {f.path for f in found if f.kind == "canary"}
    assert paths == {"samples/note.docx", "samples/note.pdf"}


def test_sheet_names_are_checked_but_structural_part_names_are_not(git_repo, scanner):
    samples = git_repo / "samples"
    samples.mkdir()
    write_xlsx(samples / "clean.xlsx", [("Summary", "visible", {"A1": 1}), ("Limits", "visible", {"A1": 2}), ("Sources", "visible", {})])
    assert blocking(scan_worktree(git_repo, scanner)) == []  # contains xl/worksheets/sheet2.xml internally
    write_xlsx(samples / "leaky.xlsx", [("Summary", "visible", {}), ("Sheet2", "hidden", {})])
    found = blocking(scan_worktree(git_repo, scanner))
    assert [f.path for f in found] == ["samples/leaky.xlsx"]


def test_documents_outside_samples_env_files_and_secrets_block(git_repo, scanner):
    (git_repo / "docs").mkdir()
    (git_repo / "docs" / "a.csv").write_text("x", encoding="utf-8")
    (git_repo / ".env.local").write_text("X=1", encoding="utf-8")
    key = "AKIA" + "Q" * 16
    user_path = "C:" + "\\Users\\" + "someone\\file.txt"
    (git_repo / "config.py").write_text(f'KEY = "{key}"\nPATH = r"{user_path}"\n', encoding="utf-8")
    kinds = {(f.path, f.kind, f.detail) for f in blocking(scan_worktree(git_repo, scanner))}
    assert ("docs/a.csv", "forbidden file", "documents may only be published under samples/") not in kinds  # *.csv is ignored
    assert any(p == ".env.local" for p, _, _ in kinds) is False  # .env.* is ignored as well
    details = {d for p, k, d in kinds if p == "config.py"}
    assert details == {"aws access key id", "local windows user path"}


def test_forced_env_file_is_blocked(git_repo, scanner):
    (git_repo / ".env").write_text("IPO_NOTE_PROFILE=demo\n", encoding="utf-8")
    git(git_repo, "add", "-f", ".env")
    found = blocking(scan_worktree(git_repo, scanner))
    assert [(f.path, f.kind) for f in found] == [(".env", "forbidden file")]


def test_pictures_need_a_human_check_but_do_not_block(git_repo, scanner):
    (git_repo / "docs").mkdir()
    (git_repo / "docs" / "screen.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    findings = scan_worktree(git_repo, scanner)
    assert blocking(findings) == []
    assert [f.kind for f in findings] == ["picture"]


def test_staged_scan_reads_the_staged_version(git_repo, scanner):
    path = git_repo / "calc.py"
    path.write_text("LIMIT = 'Demo Secret Holdings'\n", encoding="utf-8")
    git(git_repo, "add", "calc.py")
    path.write_text("LIMIT = 'clean now'\n", encoding="utf-8")  # fixed in the working tree, but not restaged
    assert [f.path for f in blocking(scan_staged(git_repo, scanner))] == ["calc.py"]
    git(git_repo, "add", "calc.py")
    assert blocking(scan_staged(git_repo, scanner)) == []


def test_history_scan_finds_removed_values_and_commit_messages(git_repo, scanner):
    path = git_repo / "data.md"
    path.write_text("net worth 4,321.09\n", encoding="utf-8")
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-q", "-m", "first")
    path.write_text("cleaned\n", encoding="utf-8")
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-q", "-m", "remove the Demo Secret Holdings figure")
    assert blocking(scan_worktree(git_repo, scanner)) == []  # the tree is clean now...
    history = blocking(scan_history(git_repo, scanner))
    assert any(f.path.endswith("data.md") and f.kind == "canary" for f in history)  # ...but history is not
    assert any(f.path.startswith("(commit message") for f in history)


def test_history_scan_on_empty_repository(git_repo, scanner):
    assert scan_history(git_repo, scanner) == []


def test_a_name_found_by_chance_inside_a_hash_does_not_block_but_a_name_in_text_still_does(git_repo):
    scanner = LeakScanner(["QzX9"])  # a synthetic four-letter canary
    hashed = "sha512-Ab3dE9fGh1JkL0mN7pQr5StUvW2xYz8+qZx9Kc4Lm6Np1Qr3St5Uv7Wx9Yz0Ab2Cd4Ef6Gh8Ij0Kl2Mn4Op6Qr8St=="
    (git_repo / "package-lock.json").write_text(f'{{"integrity": "{hashed}"}}\n', encoding="utf-8")
    assert blocking(scan_worktree(git_repo, scanner)) == []
    for text in ("Exposure to QzX9 group\n", "see qzx9ExposureReport2026AnnexPartOneFinalVersionTwo\n"):
        (git_repo / "notes.md").write_text(text, encoding="utf-8")
        assert [f.kind for f in blocking(scan_worktree(git_repo, scanner))] == ["canary"], text


def test_route_source_named_runs_is_code_not_run_data():
    from ipo_note.guard.leak import LeakScanner
    scan = LeakScanner([]).scan_path
    assert not scan("web/src/app/(desk)/runs/[runId]/findings/page.tsx")
    assert scan("runs/demo/graph/runs/RUN-1/note.docx")
    assert scan("samples/runs/out.json")
    assert scan("web/src/app/cache/x.ts")


def test_anchored_runs_rule_satisfies_gitignore_check(tmp_path):
    from ipo_note.guard.leak import check_gitignore
    rules = [".env", "/runs/", "cache/", "logs/", "profiles/bank/", "*.pdf", "*.xlsx", "*.docx", "*.pptx", "*.csv"]
    (tmp_path / ".gitignore").write_text("\n".join(rules) + "\n", encoding="utf-8")
    assert check_gitignore(tmp_path) == []
