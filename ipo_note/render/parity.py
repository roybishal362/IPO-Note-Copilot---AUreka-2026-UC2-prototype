"""The Excel parity test: recalculate the saved workbook in Excel and compare every formula cell with Python.

This is what lets the workbook claim "every calculated cell is a live formula" honestly: a formula that Excel
evaluates to anything other than the value the engine computed is reported, not trusted. Excel is driven through
COM on Windows; where Excel is absent the check reports that it could not run, never that it passed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from ipo_note.render.xlsx import FormulaCell

TOLERANCE = 1e-9  # relative; Excel works in binary doubles, the engine in 40-digit decimals


class ExcelUnavailable(RuntimeError):
    pass


@dataclass
class ParityReport:
    checked: int = 0
    mismatches: list[tuple[FormulaCell, object]] = field(default_factory=list)
    saved: bool = False

    @property
    def ok(self) -> bool:
        return self.checked > 0 and not self.mismatches

    def describe(self) -> str:
        if self.ok:
            return f"parity: all {self.checked} formula cells equal the engine's values in Excel"
        lines = [f"parity: {len(self.mismatches)} of {self.checked} formula cells differ"]
        for cell, got in self.mismatches[:20]:
            lines.append(f"  {cell.sheet}!{cell.cell} {cell.metric_id}: engine {cell.expected}, Excel {got!r}")
        return "\n".join(lines)


def _same(expected: Decimal, got: object) -> bool:
    if isinstance(got, bool) or not isinstance(got, (int, float)):
        return False
    want = float(expected)
    return abs(got - want) <= TOLERANCE * max(1.0, abs(want))


def recalculate_and_compare(path: Path, formulas: list[FormulaCell], *, save: bool = True) -> ParityReport:
    """Open the workbook in Excel, recalculate everything, compare, and (by default) save the recalculated file so
    that every formula carries its cached value for viewers that do not recalculate."""
    try:
        import pythoncom
        import win32com.client as client
    except ImportError as exc:  # pragma: no cover - non-Windows
        raise ExcelUnavailable("pywin32 is not installed") from exc
    pythoncom.CoInitialize()  # balanced below: another COM user in this process may have uninitialised the thread
    try:
        excel = client.DispatchEx("Excel.Application")
    except Exception as exc:  # noqa: BLE001 - COM raises many types
        pythoncom.CoUninitialize()
        raise ExcelUnavailable(f"Excel could not be started: {exc}") from exc
    report = ParityReport()
    book = None
    try:
        excel.Visible = False
        excel.DisplayAlerts = False
        book = excel.Workbooks.Open(str(path.resolve()))
        excel.CalculateFull()
        for cell in formulas:
            got = book.Worksheets(cell.sheet).Range(cell.cell).Value2
            report.checked += 1
            if not _same(cell.expected, got):
                report.mismatches.append((cell, got))
        if save:
            book.Save()
            report.saved = True
    finally:
        if book is not None:
            book.Close(SaveChanges=False)
        excel.Quit()
        del book, excel
        pythoncom.CoUninitialize()
    return report
