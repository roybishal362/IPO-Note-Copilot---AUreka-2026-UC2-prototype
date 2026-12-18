"""Everything a run puts in front of a committee, written in one go from one result."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ipo_note.pipeline import RunResult, write_outputs
from ipo_note.render.exreport import write_exception_report
from ipo_note.render.note import AuditStamp, write_note
from ipo_note.render.xlsx import write_workbook


@dataclass(frozen=True)
class RenderedBundle:
    files: tuple[Path, ...]
    notes: tuple[str, ...]  # what each writer said, for example that Excel was not available for the parity check
    formula_cells: int
    parity_failures: tuple[str, ...]  # a workbook whose formulas Excel does not evaluate to the engine's values


def render_bundle(result: RunResult, folder: Path, *, office: bool, trail: AuditStamp | None = None) -> RenderedBundle:
    """The run record, the Working workbook, the IC note and the exception report. With `office`, Excel recalculates
    both workbooks and compares every formula cell, and Word makes the PDFs; without it the files are written as they
    are and say so. `trail` is the audit trail's head, printed on the note."""
    written = write_outputs(result, folder)
    book = write_workbook(result, folder, verify=office)
    note = write_note(result, folder, pdf=office, trail=trail)
    report = write_exception_report(result, folder, verify=office)
    files = [*written, book.path, note.docx, report.xlsx, report.docx]
    files += [f for f in (note.pdf, report.pdf) if f is not None]
    failures = tuple(p.describe() for p in (book.parity, report.parity) if p is not None and not p.ok)
    return RenderedBundle(tuple(files), (book.note, note.note, report.note), book.formula_cells, failures)
