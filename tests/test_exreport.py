"""The exception report: the workbook's counts agree with the findings, the PDF reads, nothing is hidden."""

from __future__ import annotations

import sys
from datetime import datetime
from decimal import Decimal as D

import pytest
from calc_fixtures import CR
from docx import Document
from openpyxl import load_workbook
from test_pipeline import demo_documents, request

from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.pipeline import RunRequest, RunState, assemble
from ipo_note.records import IST, ExceptionStatus, Resolution, ResolutionKind
from ipo_note.render.exreport import (
    build_exception_doc, build_exception_workbook, report_name, write_exception_report,
)
from ipo_note.render.parity import ExcelUnavailable, recalculate_and_compare
from ipo_note.settings import load_settings


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


@pytest.fixture(scope="module")
def run(profile):
    return assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))


def _text(doc) -> str:
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


def test_the_workbook_has_the_four_sheets_and_every_finding(run):
    wb, formulas = build_exception_workbook(run)
    assert wb.sheetnames == ["Summary", "Findings", "Options", "Resolutions"]
    findings = wb["Findings"]
    ids = [findings.cell(row=r, column=1).value for r in range(4, 4 + len(run.exceptions))]
    assert ids == [e.exception_id for e in run.exceptions]
    assert findings.cell(row=4 + len(run.exceptions), column=1).value is None  # nothing extra, nothing cut off
    assert formulas and all(f.sheet == "Summary" for f in formulas)
    assert findings.auto_filter.ref and findings.freeze_panes == "C4"


def test_the_summary_counts_are_formulas_not_typed_numbers(run):
    wb, formulas = build_exception_workbook(run)
    summary = wb["Summary"]
    for f in formulas:
        assert str(summary[f.cell].value).startswith("="), f.cell


def test_findings_text_stays_text(profile):
    from ipo_note.records import ExceptionRecord

    result = assemble(demo_documents(), profile, request())
    hostile = result.exceptions[0].model_copy(update={"title": '=HYPERLINK("http://example.org","x")'})
    result.exceptions[0] = hostile
    wb, _ = build_exception_workbook(result)
    cell = wb["Findings"]["E4"]
    assert cell.data_type == "s" and cell.quotePrefix
    assert isinstance(hostile, ExceptionRecord)


def test_the_document_names_what_blocks_approval_and_each_decision_needed(run):
    text = _text(build_exception_doc(run))
    assert "These open critical findings block approval" in text
    blocking = [e for e in run.exceptions if e.blocks_approval]
    assert blocking and all(e.exception_id in text for e in blocking)
    needs = [e for e in run.exceptions if e.needs_attention and e.severity in ("critical", "major")]
    assert all(e.exception_id in text for e in needs)
    assert "annex: how to read this report" in text.lower() and "reopened" in text


def test_a_decided_finding_shows_who_decided_it_and_why(profile):
    first = assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))
    target = next(e for e in first.exceptions if e.code == "breach" or e.severity == "major")
    res = Resolution(exception_id=target.exception_id, fingerprint=target.fingerprint, kind=ResolutionKind.ACCEPTED,
                     rationale="Reviewed with the credit team; accepted as a deviation.", resolved_by="Checker One",
                     resolved_at=datetime(2026, 12, 16, 11, 0, tzinfo=IST))
    req = RunRequest(reviewer=first.request.reviewer, state=RunState(resolutions=(res,)))
    second = assemble(demo_documents(), profile, req)
    decided = next(e for e in second.exceptions if e.exception_id == target.exception_id)
    assert decided.status in (ExceptionStatus.RESOLVED, ExceptionStatus.ACKNOWLEDGED) and decided.resolution
    text = _text(build_exception_doc(second))
    assert "Checker One" in text and "accepted as a deviation" in text
    wb, _ = build_exception_workbook(second)
    rows = [[c.value for c in row] for row in wb["Resolutions"].iter_rows(min_row=4)]
    assert any(r[0] == target.exception_id and r[6] == "Checker One" for r in rows)


def test_options_for_a_conflict_are_listed_with_their_sources(profile):
    docs = demo_documents(lot_in_rhp=D(75), with_lot_in_nse=D(70))
    result = assemble(docs, profile, request())
    conflicts = [e for e in result.exceptions if e.options]
    assert conflicts
    wb, _ = build_exception_workbook(result)
    rows = [[c.value for c in row] for row in wb["Options"].iter_rows(min_row=4)]
    assert {r[0] for r in rows} >= {e.exception_id for e in conflicts}
    assert "proposed" in _text(build_exception_doc(result))


def test_the_file_name_is_safe_and_stable(run):
    assert report_name(run) == "Exception_Report_Demo_Optics_Limited_2026-10-15"


def test_without_excel_or_word_the_files_are_still_written(run, tmp_path):
    out = write_exception_report(run, tmp_path, verify=False)
    assert out.xlsx.is_file() and out.docx.is_file() and out.pdf is None and out.parity is None
    assert Document(str(out.docx)).tables


@pytest.mark.skipif(sys.platform != "win32", reason="Excel and Word are driven through COM")
def test_excel_agrees_with_the_counts_and_word_makes_the_pdf(run, tmp_path):
    out = write_exception_report(run, tmp_path)
    if out.parity is None or out.pdf is None:
        pytest.skip(out.note)
    assert out.parity.ok and out.parity.checked > 20
    assert out.pdf.stat().st_size > 5_000 and out.pages and out.pages >= 2


@pytest.mark.skipif(sys.platform != "win32", reason="needs Excel")
def test_the_counts_follow_the_findings_when_a_row_changes(run, tmp_path):
    wb, formulas = build_exception_workbook(run)
    findings = wb["Findings"]
    findings["B4"].value = "info"  # a reviewer re-grades the first finding in the sheet
    path = tmp_path / "regraded.xlsx"
    wb.save(path)
    try:
        report = recalculate_and_compare(path, formulas, save=False)
    except ExcelUnavailable:
        pytest.skip("Excel is not available")
    first = run.exceptions[0]
    moved = {cell.metric_id for cell, _ in report.mismatches}
    assert f"count:{first.category.value}:{first.severity}" in moved  # the summary moved with the row
