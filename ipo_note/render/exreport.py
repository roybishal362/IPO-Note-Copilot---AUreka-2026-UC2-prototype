"""The exception report: every finding of a run, for the reviewer who has to decide them.

Two files from one source, so they cannot disagree:

* an Excel workbook, filterable, whose summary counts are live formulas over the findings sheet (and are checked in
  Excel the same way the Working workbook is);
* a PDF (made by Word) laid out for reading: what blocks approval, each finding that needs a decision with its
  evidence and options, then the minor and informational items and the record of what was resolved, by whom and why.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from docx.document import Document as DocxDocument
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from ipo_note.pipeline import RunResult
from ipo_note.records import ExceptionCategory, ExceptionRecord, ExceptionStatus
from ipo_note.render.word import GREY, NAVY, SEVERITY_FILL, WordDoc, export_pdf
from ipo_note.render.word import runs as _runs
from ipo_note.render.word import shade as _shade
from ipo_note.render.xlsx import FormulaCell, _header, _text, _title, _widths

if TYPE_CHECKING:
    from ipo_note.render.parity import ParityReport

NAVY_HEX = "1F3A5F"
SEVERITIES = ("critical", "major", "minor", "info")
MEANING = {
    "critical": "Blocks approval. The run cannot be approved while one is open.",
    "major": "Must be reviewed before the figures or conclusions it touches are relied on.",
    "minor": "Worth a look; unlikely to change a conclusion.",
    "info": "For the record. May be acknowledged together.",
}
STATUS_MEANING = {
    ExceptionStatus.OPEN: "Not yet decided.",
    ExceptionStatus.RESOLVED: "A reviewer chose a value or accepted the finding; the decision is recorded below.",
    ExceptionStatus.ACKNOWLEDGED: "Information only; a reviewer has seen it.",
    ExceptionStatus.REOPENED: "A reviewer decided an earlier version of this finding; the facts have changed since, so "
                              "it needs deciding again.",
}
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
TINT = {"critical": "F6CFCF", "major": "FBE7C2", "minor": "FFF8DC", "info": "ECECEC"}


def report_name(result: RunResult) -> str:
    return _SAFE.sub("_", f"Exception_Report_{result.inputs.company or 'issuer'}_{result.as_of.isoformat()}")


def _resolution_text(e: ExceptionRecord) -> str:
    r = e.resolution
    if r is None:
        return e.note or ""
    value = f"{r.selected_value} (source: {r.source}). " if r.selected_value else ""
    return f"{r.kind.value.replace('_', ' ')}: {value}{r.rationale}"


# ------------------------------------------------------------------------------------------------ Excel


def _cross_checks(result: RunResult) -> list[list[str]]:
    """Keep the AI comparisons outside finding counts, decisions and approval formulas."""
    rows = []
    if result.ai_checks:
        for field in result.ai_checks.readings("differs"):
            if field.code:
                rows.append([field.label, *(f"{s.value} ({s.doc_id}, PDF p. {s.page})\n“{s.quote}”"
                                            for s in (field.code, field.ai))])
    return rows


_CROSS_LABELS = ["Issue term", "Working", "AI second reading"]
_CROSS_TEXT = "Review both passages. Only the working value enters calculations. This does not block approval."


def build_exception_workbook(result: RunResult) -> tuple[Workbook, list[FormulaCell]]:
    wb = Workbook()
    findings = wb.active
    assert findings is not None
    findings.title = "Findings"
    summary = wb.create_sheet("Summary", 0)
    options = wb.create_sheet("Options")
    resolutions = wb.create_sheet("Resolutions")
    exceptions = list(result.exceptions)
    last = max(4, 3 + len(exceptions))
    _findings_sheet(findings, exceptions)
    formulas = _summary_sheet(summary, result, last)
    _options_sheet(options, exceptions)
    _resolutions_sheet(resolutions, exceptions)
    if differences := _cross_checks(result):
        sheet = wb.create_sheet("AI cross-check")
        _title(sheet, "AI cross-check differs", _CROSS_TEXT)
        _header(sheet, 3, _CROSS_LABELS)
        _widths(sheet, [30, 64, 64])
        for row, values in enumerate(differences, start=4):
            for col, value in zip("ABC", values, strict=True):
                _text(sheet, f"{col}{row}", value, alignment=Alignment(wrap_text=True, vertical="top"))
    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.properties.title = f"Exception report · {result.inputs.company or ''}".strip()
    return wb, formulas


def _findings_sheet(ws: Worksheet, exceptions: list[ExceptionRecord]) -> None:
    _title(ws, "Findings", "Every finding of the run, most serious first. Filter on any column.")
    header = ["Id", "Severity", "Kind", "Code", "Finding", "Detail", "Subject", "Status", "Needs a decision",
              "Blocks approval", "Proposed action", "Evidence", "Options", "Resolution", "Resolved by", "At"]
    _header(ws, 3, header)
    wrap = Alignment(wrap_text=True, vertical="top")
    for row, e in enumerate(exceptions, start=4):
        r = e.resolution
        values = [e.exception_id, e.severity, e.category.label, e.code, e.title, e.detail, e.subject, e.status.value,
                  "yes" if e.needs_attention else "no", "yes" if e.blocks_approval else "no", e.proposed or "",
                  "; ".join(e.evidence), str(len(e.options)), _resolution_text(e),
                  r.resolved_by if r else "", r.resolved_at.isoformat(timespec="minutes") if r else ""]
        for col, value in enumerate(values, start=1):
            _text(ws, ws.cell(row=row, column=col).coordinate, value, alignment=wrap)
        ws.cell(row=row, column=2).fill = PatternFill("solid", fgColor=TINT[e.severity])
    _widths(ws, [18, 10, 22, 22, 44, 70, 28, 13, 12, 12, 38, 40, 9, 54, 20, 18])
    ws.freeze_panes = "C4"
    ws.auto_filter.ref = f"A3:{ws.cell(row=3, column=len(header)).column_letter}{max(4, 3 + len(exceptions))}"


def _summary_sheet(ws: Worksheet, result: RunResult, last: int) -> list[FormulaCell]:
    s = result.exception_summary
    _title(ws, f"Exception report · {result.inputs.company or 'issuer'}",
           f"Run {result.fingerprint[:12]} · tested at {result.as_of} · {s.headline}")
    _text(ws, "A4", "Can the run be approved?", font=Font(bold=True))
    _text(ws, "B4", "yes: no open critical finding" if s.can_approve else
          f"no: {len(s.blocking)} open critical finding(s)",
          font=Font(bold=True, color="2E7D32" if s.can_approve else "B01E1E"))
    _header(ws, 6, ["Kind of finding", *SEVERITIES, "Total", "Still to decide"])
    formulas: list[FormulaCell] = []
    cats = [c for c in ExceptionCategory]
    exceptions = list(result.exceptions)

    def sevs(c: ExceptionCategory, sev: str) -> int:
        return sum(1 for e in exceptions if e.category is c and e.severity == sev)

    for i, cat in enumerate(cats, start=7):
        _text(ws, f"A{i}", cat.label)
        for col, sev in zip("BCDE", SEVERITIES, strict=True):
            ws[f"{col}{i}"] = (f'=SUMPRODUCT((Findings!$C$4:$C${last}=$A{i})*(Findings!$B$4:$B${last}={col}$6))')
            formulas.append(FormulaCell("Summary", f"{col}{i}", f"count:{cat.value}:{sev}",
                                        Decimal(sevs(cat, sev))))
        ws[f"F{i}"] = f"=SUM(B{i}:E{i})"
        formulas.append(FormulaCell("Summary", f"F{i}", f"count:{cat.value}:all",
                                    Decimal(sum(sevs(cat, sev) for sev in SEVERITIES))))
        ws[f"G{i}"] = f'=SUMPRODUCT((Findings!$C$4:$C${last}=$A{i})*(Findings!$I$4:$I${last}="yes"))'
        formulas.append(FormulaCell("Summary", f"G{i}", f"count:{cat.value}:open",
                                    Decimal(sum(1 for e in exceptions if e.category is cat and e.needs_attention))))
    total_row = 7 + len(cats)
    _text(ws, f"A{total_row}", "Total", font=Font(bold=True))
    for col in "BCDEFG":
        ws[f"{col}{total_row}"] = f"=SUM({col}7:{col}{total_row - 1})"
        ws[f"{col}{total_row}"].font = Font(bold=True)
    for col, sev in zip("BCDE", SEVERITIES, strict=True):
        formulas.append(FormulaCell("Summary", f"{col}{total_row}", f"count:total:{sev}",
                                    Decimal(sum(1 for e in exceptions if e.severity == sev))))
    formulas.append(FormulaCell("Summary", f"F{total_row}", "count:total:all", Decimal(len(exceptions))))
    formulas.append(FormulaCell("Summary", f"G{total_row}", "count:total:open",
                                Decimal(sum(1 for e in exceptions if e.needs_attention))))
    r = total_row + 2
    _text(ws, f"A{r}", "What the severities mean", font=Font(bold=True, color=NAVY_HEX))
    for k, sev in enumerate(SEVERITIES, start=r + 1):
        _text(ws, f"A{k}", sev, fill=PatternFill("solid", fgColor=TINT[sev]))
        _text(ws, f"B{k}", MEANING[sev])
    _widths(ws, [30, 11, 11, 11, 11, 11, 16])
    return formulas



def _options_sheet(ws: Worksheet, exceptions: list[ExceptionRecord]) -> None:
    _title(ws, "Options", "Where sources disagree: each candidate value, the source that states it, and the proposal.")
    _header(ws, 3, ["Finding id", "Finding", "Candidate", "Value", "Source", "Rank", "Proposed"])
    row = 4
    for e in exceptions:
        for opt in e.options:
            for col, value in zip("ABCDEFG", [e.exception_id, e.title, opt.ref, opt.value, opt.source,
                                              str(opt.rank), "yes" if opt.proposed else ""], strict=True):
                _text(ws, f"{col}{row}", value, alignment=Alignment(wrap_text=True, vertical="top"))
            row += 1
    _widths(ws, [18, 44, 30, 28, 36, 7, 10])
    ws.freeze_panes = "A4"


def _resolutions_sheet(ws: Worksheet, exceptions: list[ExceptionRecord]) -> None:
    _title(ws, "Resolutions", "What reviewers decided, by whom, when and why. A resolution applies only to the version "
                              "of the finding it answered.")
    _header(ws, 3, ["Finding id", "Finding", "Decision", "Value chosen", "Source", "Rationale", "By", "At", "Status now"])
    row = 4
    for e in exceptions:
        r = e.resolution
        if r is None:
            continue
        for col, value in zip("ABCDEFGHI", [e.exception_id, e.title, r.kind.value.replace("_", " "),
                                            r.selected_value or "", r.source or "", r.rationale, r.resolved_by,
                                            r.resolved_at.isoformat(timespec="minutes"), e.status.value], strict=True):
            _text(ws, f"{col}{row}", value, alignment=Alignment(wrap_text=True, vertical="top"))
        row += 1
    _widths(ws, [18, 44, 16, 28, 30, 60, 22, 18, 12])
    ws.freeze_panes = "A4"


# ------------------------------------------------------------------------------------------------- Word


class _Report(WordDoc):
    def __init__(self, result: RunResult):
        super().__init__(header="Exception report · for the reviewer · not part of the committee papers until decided",
                         footer=f"Run {result.fingerprint[:12]}")
        self.r = result


def _title_block(n: _Report) -> None:
    r = n.r
    p = n.doc.add_paragraph()
    _runs(p, "Exception report", bold=True, size=16, color=NAVY)
    n.para(f"{r.inputs.company or 'The issuer'} · {r.board} issue · tested at {r.as_of} ({r.as_of_basis}) · "
           f"run {r.fingerprint[:12]}", size=9, color=GREY)
    s = r.exception_summary
    t = n.table(None, [17.4], [[f"Approval: {s.headline}"], [f"Policy: {r.compliance.summary.headline}"]])
    for row in t.rows:
        _shade(row.cells[0], "DFF0D8" if s.can_approve else "F4CCCC")


def _matrix(n: _Report) -> None:
    n.heading("1. Summary")
    exceptions = list(n.r.exceptions)
    rows: list[list[str]] = []
    fills: dict[tuple[int, int], str] = {}
    for cat in ExceptionCategory:
        counts = [sum(1 for e in exceptions if e.category is cat and e.severity == sev) for sev in SEVERITIES]
        if not any(counts):
            continue
        open_ = sum(1 for e in exceptions if e.category is cat and e.needs_attention)
        rows.append([cat.label, *[str(c) if c else "-" for c in counts], str(sum(counts)), str(open_)])
    totals = [sum(1 for e in exceptions if e.severity == sev) for sev in SEVERITIES]
    rows.append(["Total", *map(str, totals), str(len(exceptions)), str(sum(1 for e in exceptions if e.needs_attention))])
    n.table(["Kind", *[s.capitalize() for s in SEVERITIES], "Total", "To decide"], [5.4, 1.9, 1.9, 1.9, 1.9, 2.0, 2.4],
            rows, fills, bold_first=True)
    blocking = [e for e in exceptions if e.blocks_approval]
    if blocking:
        n.para("These open critical findings block approval:", bold=True, keep_next=True)
        n.table(["Id", "Finding"], [3.6, 13.8], [[e.exception_id, e.title] for e in blocking],
                {(i, 0): SEVERITY_FILL["critical"] for i in range(len(blocking))})


def _finding_block(n: _Report, e: ExceptionRecord) -> None:
    rows = [["Finding", f"{e.title}  ({e.exception_id})"],
            ["Severity · kind · status", f"{e.severity} · {e.category.label} · {e.status.value}"],
            ["Detail", e.detail], ["About", e.subject]]
    if e.evidence:
        rows.append(["Evidence", "; ".join(e.evidence)])
    if e.proposed:
        rows.append(["Proposed", e.proposed])
    if e.status is ExceptionStatus.REOPENED:
        rows.append(["Why reopened", e.note or STATUS_MEANING[ExceptionStatus.REOPENED]])
    elif e.note:
        rows.append(["Note", e.note])
    t = n.table(None, [3.6, 13.8], rows, {(0, 0): SEVERITY_FILL[e.severity], (1, 0): SEVERITY_FILL[e.severity]},
                bold_first=True, keep_together=True)
    t.rows[0].cells[1].paragraphs[0].runs[0].bold = True
    if e.options:
        n.table(["Candidate value", "Source", "Rank", "Proposed"], [5.4, 7.6, 1.8, 2.6],
                [[o.value, f"{o.source} ({o.ref})", str(o.rank), "proposed" if o.proposed else ""] for o in e.options])


def _decisions(n: _Report) -> None:
    open_items = [e for e in n.r.exceptions if e.needs_attention and e.severity in ("critical", "major")]
    n.heading("2. Findings that need a decision")
    if not open_items:
        n.para("No critical or major finding is waiting for a decision.")
        return
    n.para(f"{len(open_items)} finding(s), most serious first. Each can be decided at gate G1; a decision records the "
           "value chosen, the source, the reason, who decided and when.", size=9, color=GREY)
    for e in open_items:
        _finding_block(n, e)


def _rest(n: _Report) -> None:
    rest = [e for e in n.r.exceptions if e.needs_attention and e.severity in ("minor",)]
    info = [e for e in n.r.exceptions if e.severity == "info" and e.status is ExceptionStatus.OPEN]
    n.heading("3. Minor and informational findings")
    if not rest and not info:
        n.para("None.")
        return
    for label, items in (("Minor", rest), ("For the record", info)):
        if items:
            n.para(f"{label}: {len(items)}", bold=True, keep_next=True)
            n.table(["Id", "Kind", "Finding"], [3.6, 4.0, 9.8],
                    [[e.exception_id, e.category.label, e.title] for e in items],
                    {(i, 0): SEVERITY_FILL[e.severity] for i, e in enumerate(items)})


def _record(n: _Report) -> None:
    done = [e for e in n.r.exceptions if e.resolution is not None and e.status is not ExceptionStatus.REOPENED]
    n.heading("4. Decided findings")
    if not done:
        n.para("Nothing has been decided yet.")
        return
    n.table(["Id", "Finding", "Decision", "By · when"], [3.2, 5.2, 6.0, 3.0],
            [[e.exception_id, e.title, _resolution_text(e),
              f"{e.resolution.resolved_by} · {e.resolution.resolved_at.strftime('%d %b %Y %H:%M')}"]
             for e in done if e.resolution is not None])


def _annex(n: _Report) -> None:
    n.heading("Annex: how to read this report")
    n.table(["Severity", "Meaning"], [3.0, 14.4], [[s, MEANING[s]] for s in SEVERITIES],
            {(i, 0): SEVERITY_FILL[s] for i, s in enumerate(SEVERITIES)}, bold_first=True)
    n.table(["Status", "Meaning"], [3.0, 14.4], [[s.value, m] for s, m in STATUS_MEANING.items()], bold_first=True)
    n.para("A decision applies only to the version of the finding it answered. If the fact behind a finding changes, "
           "the finding returns as reopened rather than keeping an old answer. Every decision is also written to the "
           "audit trail.", size=8.5, color=GREY)


def build_exception_doc(result: RunResult) -> DocxDocument:
    n = _Report(result)
    _title_block(n)
    _matrix(n)
    _decisions(n)
    _rest(n)
    _record(n)
    if differences := _cross_checks(result):
        n.heading("AI cross-check differs", upper=False)
        n.para(_CROSS_TEXT, size=9, color=GREY)
        n.table(_CROSS_LABELS, [3.4, 7.0, 7.0], differences, bold_first=True)
    _annex(n)
    n.doc.core_properties.title = f"Exception report · {result.inputs.company or 'issuer'}"
    return n.doc


# ---------------------------------------------------------------------------------------------- outputs


@dataclass(frozen=True)
class ReportOutput:
    xlsx: Path
    docx: Path
    pdf: Path | None
    pages: int | None
    parity: ParityReport | None  # set when Excel checked the summary counts
    note: str


def write_exception_report(result: RunResult, folder: Path, *, verify: bool = True) -> ReportOutput:
    from ipo_note.render.parity import ExcelUnavailable, recalculate_and_compare

    folder.mkdir(parents=True, exist_ok=True)
    stem = report_name(result)
    wb, formulas = build_exception_workbook(result)
    xlsx = folder / f"{stem}.xlsx"
    wb.save(xlsx)
    docx = folder / f"{stem}.docx"
    build_exception_doc(result).save(str(docx))
    notes: list[str] = []
    parity = None
    if verify:
        try:
            parity = recalculate_and_compare(xlsx, formulas)
            notes.append(parity.describe())
        except ExcelUnavailable as exc:
            notes.append(f"count check not run: {exc}")
    exported = export_pdf(docx) if verify else None
    if exported is not None:
        notes.append(exported.note)
    return ReportOutput(xlsx, docx, exported.pdf if exported else None, exported.pages if exported else None,
                        parity, " · ".join(notes) or "saved without the Excel check and the PDF")
