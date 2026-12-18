"""The IPO Working as an Excel workbook (build brief section 7).

Every calculated cell is a live formula over the cells it depends on, down to the blue input cells of the Sources
sheet, so a reviewer can change an input and watch the working move. A metric whose arithmetic Excel cannot show
(a search over whole lots) is written as a value, in grey italics, with its formula in words beside it. Text is
always written as text, never as a formula, whatever a document or a reviewer typed.

`build_workbook` returns the workbook and a list of the formula cells with the value Python computed for each; the
parity check recalculates the saved file in Excel and compares them (ipo_note.render.parity).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ipo_note.calc.anchor import CATEGORY_LABEL, ORIGIN_LABEL
from ipo_note.ingest.pii import mask
from ipo_note.pipeline import RunResult
from ipo_note.records import CalculatedMetricRecord, ComplianceStatus, MetricInput, MetricStatus

if TYPE_CHECKING:  # parity imports this module, so the type is only named here
    from ipo_note.render.parity import ParityReport
from ipo_note.verify.facts import Candidate

NAVY, TEAL, AMBER = "1F3A5F", "1B7F79", "C8821A"
PAPER, GRID = "FBF8F2", "D9D2C3"
HEAD = PatternFill("solid", fgColor=NAVY)
SECTION = PatternFill("solid", fgColor="E8E2D4")
INPUT_FILL = PatternFill("solid", fgColor="FFF8DC")
STATUS_FILL = {
    ComplianceStatus.COMPLIANT: "D8EFE0", ComplianceStatus.CONDITIONAL: "FBE7C2", ComplianceStatus.MANUAL_REVIEW: "FBE7C2",
    ComplianceStatus.BREACHED: "F6CFCF", ComplianceStatus.BLOCKED: "F6CFCF", ComplianceStatus.NOT_APPLICABLE: "ECECEC",
    ComplianceStatus.MONITORING: "E0E8F4", ComplianceStatus.NOT_SPECIFIED: "ECECEC",
}
THIN = Side(style="thin", color=GRID)

SHEET_OF = (
    (("issue.", "holding."), "Issue & Holding"),
    (("allotment.", "economics.", "market."), "Allotment & Bid Economics"),
    (("fin.",), "Financials"),
    (("valuation.",), "Valuation & Peers"),
    (("anchor.",), "Anchor Analysis"),
    (("limits.",), "Limits & Policy Tests"),
)
INVESTORS = "Anchor Investors"
ORDER = ["Summary", "Issue & Holding", "Allotment & Bid Economics", "Financials", "Valuation & Peers", "Anchor Analysis",
         INVESTORS, "Limits & Policy Tests", "Sources", "Exceptions", "Reconciliation"]
INVESTOR_FIRST_ROW = 4
INVESTOR_COLUMN = {"shares": "G", "share": "H", "amount": "I"}  # one row per investor rank, one column per figure
_INVESTOR_METRIC = re.compile(r"^anchor\.investor\.(shares|share|amount)@(\d+)$")
_MAX_FORMULA = 8000  # Excel refuses a formula of more than 8,192 characters
FORMATS = {"rupee": '#,##0.00', "rupee_per_share": '#,##0.00', "shares": '#,##0', "percent": '0.00"%"',
           "multiple": '0.00"x"', "times": '0.00"x"', "count": '0', "years": '0', "months": '0', "days": '0'}
CRORE = Decimal(10) ** 7


@dataclass(frozen=True)
class FormulaCell:
    sheet: str
    cell: str
    metric_id: str
    expected: Decimal


def _quote(sheet: str) -> str:
    return "'" + sheet.replace("'", "''") + "'"


def _text(ws: Worksheet, cell: str, value: object, **style: object) -> None:
    """Write text as text: a leading '=', '+', '-' or '@' in a document must never become a formula."""
    c = ws[cell]
    c.value = mask("" if value is None else str(value))  # personal data in a quoted passage never reaches the file
    c.data_type = "s"
    c.quotePrefix = True
    for key, v in style.items():
        setattr(c, key, v)


def _sheet_of(metric_id: str) -> str:
    for prefixes, name in SHEET_OF:
        if metric_id.startswith(prefixes):
            return name
    return "Issue & Holding"


def _section_of(metric_id: str) -> str:
    parts = metric_id.split("@")[0].split("#")[0].split(".")
    return parts[0] if len(parts) < 2 else f"{parts[0]}.{parts[1]}"


def _investor_cell(metric_id: str) -> tuple[str, str] | None:
    """Where an investor's figure sits on the Anchor Investors sheet; None for every other metric."""
    found = _INVESTOR_METRIC.match(metric_id)
    if found is None:
        return None
    return INVESTORS, f"{INVESTOR_COLUMN[found.group(1)]}{INVESTOR_FIRST_ROW + int(found.group(2)) - 1}"


def _fmt(unit: str) -> str:
    return FORMATS.get(unit, "General")


def _header(ws: Worksheet, row: int, labels: Iterable[str]) -> None:
    for i, label in enumerate(labels, start=1):
        c = ws.cell(row=row, column=i, value=label)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD
        c.alignment = Alignment(vertical="center", wrap_text=True)


def _widths(ws: Worksheet, widths: Iterable[int]) -> None:
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _title(ws: Worksheet, title: str, subtitle: str) -> None:
    _text(ws, "A1", title, font=Font(bold=True, size=14, color=NAVY))
    _text(ws, "A2", subtitle, font=Font(italic=True, color="666666"))


class _Layout:
    """Where every metric and every input lives, decided before any formula is written."""

    def __init__(self, result: RunResult):
        self.metrics = result.calc.metrics
        self.cell_of: dict[str, tuple[str, str]] = {}
        self.input_cell: dict[str, str] = {}
        self.input_rows: list[tuple[str, MetricInput]] = []  # (ref, first MetricInput seen)
        rows: dict[str, int] = {}
        last_section: dict[str, str] = {}
        self.sections: dict[str, list[tuple[int, str]]] = {}
        # a sheet reads section by section; within a section, in the order the engine computed them
        order = sorted(enumerate(self.metrics), key=lambda p: (_section_of(p[1]), p[0]))
        self.order = [metric_id for _, metric_id in order]
        for metric_id in self.order:
            placed = _investor_cell(metric_id)
            if placed is not None:
                self.cell_of[metric_id] = placed
                continue
            sheet = _sheet_of(metric_id)
            row = rows.get(sheet, 4)
            section = _section_of(metric_id)
            if last_section.get(sheet) != section:
                self.sections.setdefault(sheet, []).append((row, section))
                row += 1
                last_section[sheet] = section
            self.cell_of[metric_id] = (sheet, f"B{row}")
            rows[sheet] = row + 1
        seen: dict[str, int] = {}
        for m in self.metrics.values():
            if m.status is not MetricStatus.OK:
                continue
            for inp in m.inputs:
                if not inp.ref.startswith("metric:") and inp.ref not in seen:
                    seen[inp.ref] = 5 + len(seen)
                    self.input_rows.append((inp.ref, inp))
        self.input_cell = {ref: f"Sources!$C${row}" for ref, row in seen.items()}

    def reference(self, ref: str, from_sheet: str) -> str:
        if ref.startswith("metric:"):
            sheet, cell = self.cell_of[ref.removeprefix("metric:")]
            absolute = "$" + cell[0] + "$" + cell[1:]
            return absolute if sheet == from_sheet else f"{_quote(sheet)}!{absolute}"
        return self.input_cell[ref]


def _candidates(result: RunResult) -> dict[str, Candidate]:
    return {c.ref: c for f in result.facts.facts.values() for c in f.candidates}


def _put_value(ws: Worksheet, layout: _Layout, m: CalculatedMetricRecord, cell: str, formulas: list[FormulaCell]) -> bool:
    """A metric's value in ``cell``: a live formula where Excel can show the arithmetic (and it fits in a cell),
    otherwise the value in grey italics, or the reason it has none. True when the metric has a value."""
    target = ws[cell]
    target.number_format = _fmt(m.unit)
    if m.status is not MetricStatus.OK or m.value is None:
        label = {MetricStatus.NOT_MEANINGFUL: "NM", MetricStatus.INVALID: "invalid",
                 MetricStatus.NOT_COMPUTED: "not computed"}.get(m.status, "n/a")
        _text(ws, cell, label, font=Font(italic=True, color="9A3B3B"), alignment=Alignment(horizontal="right"))
        return False
    formula = None
    if m.excel is not None:
        formula = "=" + m.excel.format(*[layout.reference(i.ref, ws.title) for i in m.inputs])
    if formula is not None and len(formula) <= _MAX_FORMULA:
        target.value = formula
        formulas.append(FormulaCell(ws.title, cell, m.metric_id, m.value))
    else:
        target.value = float(m.value)
        target.font = Font(italic=True, color="666666")
    return True


def _link(ws: Worksheet, layout: _Layout, m: CalculatedMetricRecord, cell: str, formulas: list[FormulaCell]) -> None:
    """``cell`` shows the cell where metric ``m`` is worked out, as a live reference that the parity check also tests."""
    sheet, where = layout.cell_of[m.metric_id]
    target = ws[cell]
    target.value = f"={_quote(sheet)}!${where[0]}${where[1:]}"
    target.number_format = _fmt(m.unit)
    formulas.append(FormulaCell(ws.title, cell, m.metric_id, m.value))  # type: ignore[arg-type]


def _input_names(m: CalculatedMetricRecord) -> str:
    """The inputs by name; a long list (every line of an allocation letter) is cut, the formula holds all of them."""
    names = [i.name for i in m.inputs]
    return "; ".join(names) if len(names) <= 6 else "; ".join(names[:4]) + f"; … and {len(names) - 4} more"


def _write_metric(ws: Worksheet, layout: _Layout, m: CalculatedMetricRecord, formulas: list[FormulaCell]) -> None:
    _, cell = layout.cell_of[m.metric_id]
    row = int(cell[1:])
    ws.cell(row=row, column=1, value=m.name).alignment = Alignment(wrap_text=True, vertical="top")
    ok = _put_value(ws, layout, m, cell, formulas)
    if ok and m.unit == "rupee":
        crore = ws.cell(row=row, column=3, value=f"={cell}/{CRORE}")
        crore.number_format = '#,##0.00" cr"'
    else:
        _text(ws, f"C{row}", "")
    _text(ws, f"D{row}", {"rupee": "₹", "rupee_per_share": "₹ per share", "percent": "%"}.get(m.unit, m.unit))
    _text(ws, f"E{row}", f"{m.basis.value}{'; ' + m.period if m.period else ''}")
    _text(ws, f"F{row}", m.formula, alignment=Alignment(wrap_text=True, vertical="top"))
    _text(ws, f"G{row}", _input_names(m), alignment=Alignment(wrap_text=True, vertical="top"))
    _text(ws, f"H{row}", m.note or "", alignment=Alignment(wrap_text=True, vertical="top"),
          font=Font(color="9A3B3B") if not ok else Font(color="444444"))
    _text(ws, f"I{row}", m.metric_id, font=Font(color="999999", size=8))
    for col in range(1, 10):
        al = ws.cell(row=row, column=col).alignment
        ws.cell(row=row, column=col).alignment = Alignment(wrap_text=al.wrap_text, horizontal=al.horizontal,
                                                           vertical="top")


def _metric_sheet(ws: Worksheet, layout: _Layout, metrics: list[CalculatedMetricRecord], title: str,
                  formulas: list[FormulaCell]) -> None:
    _title(ws, title, "Black: live formula · Blue (Sources): input · Grey italic: value from the engine, formula in words")
    _header(ws, 3, ["Metric", "Value", "₹ crore", "Unit", "Basis · period", "Formula", "Inputs", "Note", "Id"])
    for m in metrics:
        _write_metric(ws, layout, m, formulas)
    for row, section in layout.sections.get(ws.title, []):
        _text(ws, f"A{row}", section.replace(".", " · ").replace("_", " ").capitalize(),
              font=Font(bold=True, color=NAVY))
        for col in range(1, 10):
            ws.cell(row=row, column=col).fill = SECTION
    _widths(ws, [46, 20, 16, 12, 22, 52, 42, 46, 24])
    ws.freeze_panes = "B4"


def _sources_sheet(ws: Worksheet, layout: _Layout, cands: dict[str, Candidate], result: RunResult) -> None:
    _title(ws, "Sources and inputs", "Every blue cell is an input; change it and the working recalculates. "
                                     "Document inputs cite the page they were read from.")
    labels = ["Reference", "Input", "Value", "Unit", "Kind", "Document", "Page", "Evidence", "Note"]
    confirmed: set[str] = set()
    if result.ai_checks and result.ai_checks.second_reader:
        from ipo_note.llm.reader import TERMS
        from ipo_note.verify.facts import concept_of

        labels.append("2nd reader: agrees")
        ws.column_dimensions["J"].width = 22
        for check in result.ai_checks.readings("agree"):
            for key in TERMS[check.field].keys:
                fact = result.facts.get(concept_of(key))
                if fact and fact.chosen:
                    confirmed.add(fact.chosen.ref)
    _header(ws, 4, labels)
    for ref, inp in layout.input_rows:
        row = int(layout.input_cell[ref].rsplit("$", 1)[1])
        c = cands.get(ref)
        kind = ("assumed" if inp.assumed else "document" if c else
                "reviewer entry" if ref.startswith("reviewer.") else "bank parameter" if ref.startswith("bank.")
                else "policy" if ref.startswith("policy.") else "derived")
        _text(ws, f"A{row}", ref, font=Font(color="777777", size=9))
        _text(ws, f"B{row}", inp.name)
        if ref in confirmed:
            _text(ws, f"J{row}", "Yes", font=Font(color=TEAL, bold=True))
        value = ws[f"C{row}"]
        value.value = float(inp.value) if isinstance(inp.value, Decimal) else str(inp.value)
        value.font, value.fill = Font(color="0000FF", bold=True), INPUT_FILL
        value.number_format = _fmt(inp.unit or "")
        _text(ws, f"D{row}", inp.unit or "")
        _text(ws, f"E{row}", kind)
        if c is not None and c.record.citation is not None:
            cite = c.record.citation
            _text(ws, f"F{row}", cite.document_id)
            _text(ws, f"G{row}", cite.printed_page or (str(cite.pdf_page) if cite.pdf_page else ""))
            _text(ws, f"H{row}", cite.quote or "", alignment=Alignment(wrap_text=True, vertical="top"))
        elif c is not None:
            _text(ws, f"F{row}", c.doc_id)
        _text(ws, f"I{row}", c.record.note if c is not None and c.record.note else "")
    _widths(ws, [34, 40, 20, 14, 16, 22, 8, 60, 40])
    ws.freeze_panes = "C5"
    _text(ws, "A3", f"Run {result.fingerprint[:12]} · profile fingerprint recorded in the run record",
          font=Font(color="777777", size=9))


def _compliance_block(ws: Worksheet, result: RunResult, start: int) -> None:
    _text(ws, f"A{start}", "Policy tests", font=Font(bold=True, size=12, color=NAVY))
    s = result.compliance.summary
    _text(ws, f"A{start + 1}", f"{s.policy_name}"
                               f"{' · version ' + s.policy_version if s.policy_version else ' · version not stated'}"
                               f" · {s.headline}", font=Font(italic=True, color="444444"))
    head = start + 3
    labels = ["Rule", "Status", "Required", "Found", "Condition", "Clause", "Section · page", "Severity", "Note",
              "Reviewer note"]
    _header(ws, head, labels)
    for i, t in enumerate(result.compliance.tests, start=head + 1):
        _text(ws, f"A{i}", f"{t.test_id} {t.title}", alignment=Alignment(wrap_text=True, vertical="top"))
        _text(ws, f"B{i}", t.status.label, font=Font(bold=True), alignment=Alignment(vertical="top"))
        ws[f"B{i}"].fill = PatternFill("solid", fgColor=STATUS_FILL.get(t.status, "FFFFFF"))
        for col, value in zip("CDEFGHIJ", [t.threshold, t.actual, t.condition, t.clause,
                                          " · ".join(p for p in (t.section, f"page {t.page}" if t.page else None) if p),
                                          t.severity, t.note, t.reviewer_note], strict=True):
            _text(ws, f"{col}{i}", value or "", alignment=Alignment(wrap_text=True, vertical="top"))
    end = head + len(result.compliance.tests) + 2
    _text(ws, f"A{end}", "Conditions", font=Font(bold=True, color=NAVY))
    lines = [("Strictest condition", s.strictest_condition), ("Largest application", s.ceiling),
             ("Approval route", s.approval)]
    for j, (label, text) in enumerate(lines, start=end + 1):
        _text(ws, f"A{j}", label, font=Font(bold=True))
        _text(ws, f"B{j}", text or "", alignment=Alignment(wrap_text=True, vertical="top"))
        ws.merge_cells(f"B{j}:H{j}")


def _exceptions_sheet(ws: Worksheet, result: RunResult) -> None:
    summary = result.exception_summary
    _title(ws, "Exceptions", summary.headline)
    _header(ws, 3, ["Id", "Category", "Severity", "Status", "Finding", "Detail", "Subject", "Resolution", "Resolved by",
                    "At"])
    for i, e in enumerate(result.exceptions, start=4):
        r = e.resolution
        values = [e.exception_id, e.category.label, e.severity, e.status.value, e.title, e.detail, e.subject,
                  (f"{r.selected_value or r.kind.value}: {r.rationale}" if r else (e.note or "")),
                  r.resolved_by if r else "", r.resolved_at.isoformat(timespec="minutes") if r else ""]
        for col, value in zip("ABCDEFGHIJ", values, strict=True):
            _text(ws, f"{col}{i}", value, alignment=Alignment(wrap_text=True, vertical="top"))
        tint = {"critical": "F6CFCF", "major": "FBE7C2", "minor": "FFF8DC", "info": "ECECEC"}[e.severity]
        ws[f"C{i}"].fill = PatternFill("solid", fgColor=tint)
    _widths(ws, [18, 22, 10, 14, 44, 70, 28, 44, 20, 18])
    ws.freeze_panes = "A4"


_SEVERITY_TINT = {"critical": "F6CFCF", "major": "FBE7C2", "minor": "FFF8DC", "info": "ECECEC"}
_SEVERITY_RANK = {"critical": 0, "major": 1, "minor": 2, "info": 3}


def _reconciliation_sheet(ws: Worksheet, result: RunResult) -> None:
    _title(ws, "Reconciliation", "Identity checks inside the sources, and every value compared with the bank's own "
                                 "working, note and exposure deck")
    _header(ws, 3, ["Check", "Result", "Expected", "Found", "Difference", "Tolerance", "Severity", "Note"])
    checks = sorted(result.calc.checks.values(), key=lambda c: c.check_id)
    for i, c in enumerate(checks, start=4):
        outcome = "could not run" if c.passed is None else "passed" if c.passed else "FAILED"
        _text(ws, f"A{i}", c.description, alignment=Alignment(wrap_text=True, vertical="top"))
        _text(ws, f"B{i}", outcome, font=Font(bold=True, color="9A3B3B" if c.passed is False else "000000"))
        crore_values = c.unit == "rupee"  # money checks are shown in crore, like the rest of the working
        for col, value in zip("CDEF", [c.expected, c.actual, c.difference, c.tolerance], strict=True):
            if value is not None:
                ws[f"{col}{i}"].value = float(value / CRORE if crore_values else value)
                ws[f"{col}{i}"].number_format = '#,##0.00" cr"' if crore_values else "#,##0.0000"
        _text(ws, f"G{i}", c.severity)
        _text(ws, f"H{i}", c.note or "", alignment=Alignment(wrap_text=True, vertical="top"))
    _widths(ws, [60, 16, 18, 18, 18, 22, 10, 70])
    row = 4 + len(checks) + 1
    report = result.reconciliation
    _text(ws, f"A{row}", "Against the bank's reference", font=Font(bold=True, size=12, color=NAVY))
    if report is None:
        _text(ws, f"A{row + 1}", "No reference working, note or deck was supplied with this pack, so nothing was "
                                 "compared with them.", font=Font(italic=True, color="666666"))
        return
    _text(ws, f"A{row + 1}", report.headline, font=Font(italic=True, color="666666"))
    _header(ws, row + 2, ["Item", "Finding", "Reference shows", "Product shows", "Document", "Where", "Severity",
                          "Explanation"])
    source_order = {"working": 0, "note": 1, "deck": 2, "documents": 3}
    ordered = sorted(report.comparisons, key=lambda c: (_SEVERITY_RANK.get(c.severity or "", 4),
                                                         source_order.get(c.source, 4), c.item_id))
    for i, comp in enumerate(ordered, start=row + 3):
        values = [comp.label, comp.kind.label, comp.reference, comp.ours or "-", comp.doc_id or "", comp.locator,
                  comp.severity or "", comp.explanation]
        for col, text in zip("ABCDEFGH", values, strict=True):
            _text(ws, f"{col}{i}", text, alignment=Alignment(wrap_text=True, vertical="top"))
        if comp.severity in _SEVERITY_TINT:
            ws[f"G{i}"].fill = PatternFill("solid", fgColor=_SEVERITY_TINT[comp.severity])


def _anchor_sheet(ws: Worksheet, result: RunResult, start: int) -> None:
    """The letter's own figures, below the anchor metrics, each with the page it was read from."""
    _text(ws, f"A{start}", "As read from the allocation letter and the exchange's post-anchor parameters",
          font=Font(bold=True, size=12, color=NAVY))
    _header(ws, start + 1, ["Field", "Value", "Unit", "Page", "Source"])
    rows = [(k, f) for k, f in sorted(result.facts.facts.items()) if k.startswith(("anchor.", "category.anchor"))
            and f.usable and ".allocation_rows." not in k]
    for i, (key, fact) in enumerate(rows, start=start + 2):
        c = fact.chosen
        value = fact.value
        _text(ws, f"A{i}", c.record.name if c else key)
        cell = ws[f"B{i}"]
        if isinstance(value, Decimal):  # a count or a share number has no decimals; an unknown unit keeps two
            cell.value = float(value)
            cell.number_format = FORMATS.get(c.record.unit or "", "#,##0.00") if c else "#,##0.00"
        elif isinstance(value, (date, datetime)):
            _text(ws, f"B{i}", value.isoformat())
        else:
            _text(ws, f"B{i}", value)
        _text(ws, f"C{i}", c.record.unit or "" if c else "")
        cite = c.record.citation if c else None
        _text(ws, f"D{i}", (cite.printed_page or str(cite.pdf_page or "")) if cite else "")
        _text(ws, f"E{i}", c.doc_id if c else "")
    if not rows:
        _text(ws, f"A{start + 2}", "No anchor allocation letter was supplied.", font=Font(italic=True, color="9A3B3B"))


def _investors_sheet(ws: Worksheet, result: RunResult, layout: _Layout, formulas: list[FormulaCell]) -> None:
    _title(ws, "Anchor investors", "One row per investor: the allocation lines of one fund house or insurer are combined. "
                                   "Shares, share and amount are live formulas over the letter's lines (Sources sheet).")
    _header(ws, 3, ["#", "Investor", "Category", "Origin", "How it was classified", "Lines", "Shares", "Share of the book",
                    "Amount allocated", "₹ crore"])
    _widths(ws, [5, 44, 28, 22, 58, 8, 14, 18, 22, 14])
    book = result.calc.anchor
    if book is None:
        _text(ws, "A4", "The allocation letter's lines were not read, so there is nothing to analyse.",
              font=Font(italic=True, color="9A3B3B"))
        return
    metrics = result.calc.metrics
    for investor in book.investors:
        row = INVESTOR_FIRST_ROW + investor.rank - 1
        ws[f"A{row}"].value = investor.rank
        _text(ws, f"B{row}", investor.label)
        _text(ws, f"C{row}", CATEGORY_LABEL[investor.category])
        _text(ws, f"D{row}", ORIGIN_LABEL[investor.origin])
        _text(ws, f"E{row}", investor.basis, alignment=Alignment(wrap_text=True, vertical="top"),
              font=Font(color="444444"))
        ws[f"F{row}"].value = len(investor.lines)
        for kind, column in INVESTOR_COLUMN.items():
            ok = _put_value(ws, layout, metrics[f"anchor.investor.{kind}@{investor.rank}"], f"{column}{row}", formulas)
            if ok and kind == "amount":
                ws[f"J{row}"].value = f"={column}{row}/{CRORE}"
                ws[f"J{row}"].number_format = '#,##0.00" cr"'
        if investor.origin == "unclassified":  # the reviewer has to decide these
            ws[f"D{row}"].fill = PatternFill("solid", fgColor=_SEVERITY_TINT["major"])
    total_row = INVESTOR_FIRST_ROW + len(book.investors)
    _text(ws, f"B{total_row}", "All investors", font=Font(bold=True))
    ws[f"F{total_row}"].value = len(book.lines)
    for metric_id, column in (("anchor.book.shares_listed", "G"), ("anchor.book.value_printed", "I")):
        m = metrics.get(metric_id)
        if m is not None and m.status is MetricStatus.OK and m.value is not None:
            _link(ws, layout, m, f"{column}{total_row}", formulas)
            if column == "I":
                ws[f"J{total_row}"].value = f"=I{total_row}/{CRORE}"
                ws[f"J{total_row}"].number_format = '#,##0.00" cr"'
    for col in range(1, 11):
        ws.cell(row=total_row, column=col).border = Border(top=THIN)
        ws.cell(row=total_row, column=col).font = Font(bold=True)
    ws.freeze_panes = "C4"


def _summary_sheet(ws: Worksheet, result: RunResult, layout: _Layout, formulas: list[FormulaCell]) -> None:
    x, c, e = result.inputs, result.compliance.summary, result.exception_summary
    _title(ws, f"IPO working · {x.company or 'issuer not identified'}",
           f"{result.board} issue · tested at {result.as_of.isoformat()} ({result.as_of_basis}) · "
           f"run {result.fingerprint[:12]}")
    facts = [("Policy", f"{c.policy_name} · {'version ' + c.policy_version if c.policy_version else 'version not stated'}"),
             ("Compliance", c.headline), ("Strictest condition", c.strictest_condition or "-"),
             ("Largest application the limits allow", c.ceiling or "-"), ("Approval route", c.approval or "-"),
             ("Exceptions", e.headline)]
    for i, (label, text) in enumerate(facts, start=4):
        _text(ws, f"A{i}", label, font=Font(bold=True), alignment=Alignment(vertical="top"))
        _text(ws, f"B{i}", text, alignment=Alignment(wrap_text=True, vertical="top"))
        ws.merge_cells(f"B{i}:F{i}")
        ws.row_dimensions[i].height = 32
    key = [("issue.size@cap", "Issue size at the cap"), ("valuation.market_cap@cap", "Post-issue market capitalisation at the cap"),
           ("valuation.pe@cap#standard", "P/E at the cap"), ("valuation.pb@cap#standard", "Price to book at the cap"),
           ("holding.free_float#template", "Free float (the working's definition)"),
           ("allotment.application_amount#standard", "Application in whole lots"),
           ("allotment.application_pct_post#standard", "Application as a share of post-issue capital"),
           ("allotment.threshold.holding", "QIB subscription the holding limit needs"),
           ("anchor.concentration.top5_share", "Anchor book held by the five largest investors"),
           ("anchor.origin.share@domestic", "Anchor book held by domestic institutions")]
    _header(ws, 11, ["Key figure", "Value", "₹ crore", "Unit", "Where"])
    row = 12
    for metric_id, label in key:
        m = result.calc.metrics.get(metric_id)
        if m is None or m.status is not MetricStatus.OK:
            continue
        sheet, _ = layout.cell_of[metric_id]
        _text(ws, f"A{row}", label)
        _link(ws, layout, m, f"B{row}", formulas)
        if m.unit == "rupee":
            ws[f"C{row}"].value = f"=B{row}/{CRORE}"
            ws[f"C{row}"].number_format = '#,##0.00" cr"'
        _text(ws, f"D{row}", {"rupee": "₹", "percent": "%"}.get(m.unit, m.unit))
        _text(ws, f"E{row}", f"{sheet} · {metric_id}", font=Font(color="999999", size=8))
        row += 1
    _text(ws, f"A{row + 1}", "Colour key: blue = input (Sources sheet) · black = live formula · grey italic = value "
                              "from the engine (formula in words) · red = not computed, with the reason",
          font=Font(italic=True, color="666666"))
    _widths(ws, [44, 28, 16, 12, 60, 20])


def build_workbook(result: RunResult) -> tuple[Workbook, list[FormulaCell]]:
    wb = Workbook()
    wb.remove(wb.active)
    sheets = {name: wb.create_sheet(name) for name in ORDER}
    layout = _Layout(result)
    formulas: list[FormulaCell] = []
    by_sheet: dict[str, list[CalculatedMetricRecord]] = {name: [] for name in ORDER}
    for metric_id in layout.order:
        by_sheet[layout.cell_of[metric_id][0]].append(result.calc.metrics[metric_id])
    for name in ("Issue & Holding", "Allotment & Bid Economics", "Financials", "Valuation & Peers", "Anchor Analysis",
                 "Limits & Policy Tests"):
        _metric_sheet(sheets[name], layout, by_sheet[name], name, formulas)
    lims = sheets["Limits & Policy Tests"]
    _compliance_block(lims, result, 6 + max((int(layout.cell_of[m.metric_id][1][1:]) for m in by_sheet[lims.title]),
                                           default=4))
    _sources_sheet(sheets["Sources"], layout, _candidates(result), result)
    _exceptions_sheet(sheets["Exceptions"], result)
    _reconciliation_sheet(sheets["Reconciliation"], result)
    anchor = sheets["Anchor Analysis"]
    _anchor_sheet(anchor, result, 6 + max((int(layout.cell_of[m.metric_id][1][1:]) for m in by_sheet[anchor.title]),
                                          default=4))
    _investors_sheet(sheets[INVESTORS], result, layout, formulas)
    _summary_sheet(sheets["Summary"], result, layout, formulas)
    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.properties.title = f"IPO working · {result.inputs.company or ''}".strip()
    wb.properties.creator = "IPO note copilot"
    return wb, formulas


_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def workbook_name(result: RunResult) -> str:
    return _SAFE.sub("_", f"IPO_Working_{result.inputs.company or 'issuer'}_{result.as_of.isoformat()}") + ".xlsx"


@dataclass(frozen=True)
class WorkbookOutput:
    path: Path
    formula_cells: int
    parity: ParityReport | None  # None when Excel was not available or not asked
    note: str


def write_workbook(result: RunResult, folder: Path, *, verify: bool = True) -> WorkbookOutput:
    """Save the working; with verify, recalculate it in Excel, compare every formula cell and keep Excel's cached
    values in the file. A failed comparison is reported, never hidden: the caller decides what to do with it."""
    from ipo_note.render.parity import ExcelUnavailable, recalculate_and_compare

    folder.mkdir(parents=True, exist_ok=True)
    wb, formulas = build_workbook(result)
    path = folder / workbook_name(result)
    wb.save(path)
    if not verify:
        return WorkbookOutput(path, len(formulas), None, "saved without the Excel parity check")
    try:
        report = recalculate_and_compare(path, formulas)
    except ExcelUnavailable as exc:
        return WorkbookOutput(path, len(formulas), None, f"parity check not run: {exc}")
    return WorkbookOutput(path, len(formulas), report, report.describe())
