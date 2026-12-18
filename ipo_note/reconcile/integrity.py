"""Checks on the reference working itself, whatever the map says: is the template sound enough to rely on?

* cells that show an error, or whose formula refers to a deleted cell (#REF!);
* a row label that states a rate the formula beside it does not use ("80% kept in deposit" with a formula at 85%);
* a day count typed into a formula (x 2 / 365) that disagrees with the working's own days cell;
* figures typed into formulas (the bank's net worth, a share count) that will not follow when the inputs change.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from ipo_note.calc.engine import CalcResult
from ipo_note.config.models import BankParams
from ipo_note.reconcile.engine import Comparison, DiffKind, DEFAULT_SEVERITY
from ipo_note.reconcile.formula import CellRef
from ipo_note.reconcile.reference import ReferenceWorkbook, cell_sort_key

ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#N/A", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!")
_DAYS_LABEL = re.compile(r"no\.?\s*of\s*days|days\s+blocked|money\s+blocked|blocked\s+for", re.IGNORECASE)
_DAY_FORMULA = re.compile(r"\*\s*\(?\s*(\d{1,3})\s*/\s*36[56]\b")
_PERCENT = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s*%")
_LITERAL = re.compile(r"(?<![\w.$:])(\d+(?:\.\d+)?)(?![\w.%:(])")
_SCALES = {Decimal(10) ** n for n in range(0, 10)} | {Decimal(365), Decimal(366), Decimal(12), Decimal(100)}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "sheet"


def _examples(refs: list[CellRef], limit: int = 8) -> str:
    shown = ", ".join(r.ref for r in refs[:limit])
    return shown + (f" and {len(refs) - limit} more" if len(refs) > limit else "")


def _finding(wb: ReferenceWorkbook, sheet: str, suffix: str, label: str, reference: str, kind: DiffKind,
             explanation: str) -> Comparison:
    return Comparison(item_id=f"integrity.{_slug(sheet)}.{suffix}", label=label, source="working", doc_id=wb.doc_id,
                      locator=sheet.strip(), reference=reference, kind=kind, severity=DEFAULT_SEVERITY[kind],
                      explanation=explanation, group=f"integrity.{_slug(sheet)}.{suffix}")


def _days_cells(wb: ReferenceWorkbook) -> list[tuple[CellRef, Decimal]]:
    found = []
    for ref, cell in wb.cells():
        if isinstance(cell.value, Decimal) and not isinstance(cell.value, bool) and 0 < cell.value <= 60 \
                and cell.value == cell.value.to_integral_value():
            label = wb.row_label(ref)
            if label and _DAYS_LABEL.search(label):
                found.append((ref, cell.value))
    return sorted(found, key=lambda x: cell_sort_key(x[0]))


def _bank_figures(bank: BankParams) -> dict[Decimal, str]:
    crore = Decimal(10) ** 7
    figures = {
        "net worth": bank.net_worth, "paid-up capital and reserves": bank.paid_up_capital_and_reserves,
        "capital funds": bank.capital_funds, "direct capital-market exposure": bank.exposure.direct_capital_market,
        "capital-market exposure in all forms": bank.exposure.capital_market_all_forms,
        "mainboard IPO exposure": bank.exposure.mainboard_ipo_outstanding,
    }
    return {(value / crore).normalize(): name for name, value in figures.items() if value}


def scan_workbook(wb: ReferenceWorkbook, *, bank: BankParams, calc: CalcResult | None = None) -> list[Comparison]:
    out: list[Comparison] = []
    days = _days_cells(wb)
    bank_figures = _bank_figures(bank)
    for sheet, cells in wb.book.sheets.items():
        name = sheet.strip()
        broken: list[CellRef] = []
        mislabelled: list[str] = []
        day_mismatch: list[CellRef] = []
        typed: dict[Decimal, list[CellRef]] = defaultdict(list)
        for ref_text, cell in cells.items():
            ref = CellRef(sheet, ref_text)
            value = cell.value
            if (isinstance(value, str) and value.strip().upper() in ERRORS) or cell.kind == "e" or \
                    (cell.formula and "#REF!" in cell.formula.upper()):
                broken.append(ref)
            formula = cell.formula
            if not formula:
                continue
            label = wb.row_label(ref) or ""
            stated = {Decimal(p) for p in _PERCENT.findall(label)}
            used = {Decimal(p) for p in _PERCENT.findall(formula)}
            if stated and used and not stated & used:
                # of several rates in the formula (a deposit share and an interest rate), the one nearest the label's
                nearest = min(used, key=lambda u: min(abs(u - s) for s in stated))
                mislabelled.append(f"{ref.ref} ('{label}') uses {nearest.normalize():f}%")
            for literal in _DAY_FORMULA.findall(formula):
                if days and Decimal(literal) not in {v for _, v in days}:
                    day_mismatch.append(ref)
            stripped = re.sub(r"'[^']*'!|[A-Za-z_][\w.]*!|\$?[A-Z]{1,3}\$?\d+", " ", formula)
            for literal in _LITERAL.findall(stripped):
                number = Decimal(literal)
                digits = len(re.sub(r"\D", "", f"{number.normalize():f}").strip("0"))
                if number in _SCALES or digits < 4 or number < 1000:
                    continue
                typed[number.normalize()].append(ref)
        if broken:
            labels = list(dict.fromkeys(lbl for r in sorted(broken, key=cell_sort_key)
                                        if (lbl := wb.row_label(r)) and lbl.upper() not in ERRORS))
            out.append(_finding(
                wb, sheet, "broken", f"Broken cells on '{name}'", f"{len(broken)} cells", DiffKind.BROKEN_TEMPLATE,
                f"{len(broken)} cells on '{name}' show an error or use a formula with a broken reference (#REF!): "
                f"{_examples(sorted(broken, key=cell_sort_key))}."
                + (f" Rows affected include {', '.join(repr(lbl) for lbl in labels[:6])}." if labels else "")
                + " Nothing computed from them can be relied on, and the sheet cannot be reused as it is."))
        if mislabelled:
            out.append(_finding(
                wb, sheet, "labels", f"Labels and formulas disagree on '{name}'", f"{len(mislabelled)} cells",
                DiffKind.MISLABELLED,
                "The rate in the row label is not the rate the formula uses: " + "; ".join(mislabelled[:5]) + "."))
        if day_mismatch:
            stated_days = ", ".join(f"{v.normalize():f} ({r.sheet.strip()}!{r.ref}, '{wb.row_label(r)}')"
                                    for r, v in days[:2])
            by_days: dict[int, list[CellRef]] = defaultdict(list)
            for r in sorted(day_mismatch, key=cell_sort_key):
                for literal in dict.fromkeys(_DAY_FORMULA.findall(wb.formula(r) or "")):
                    by_days[int(literal)].append(r)
            counted = " and ".join(f"{n} day{'s' if n != 1 else ''} in {_examples(refs, 6)}"
                                   for n, refs in sorted(by_days.items()))
            out.append(_finding(
                wb, sheet, "days", f"Day count typed into formulas on '{name}'", f"{len(day_mismatch)} cells",
                DiffKind.MISLABELLED,
                f"Formulas on '{name}' count {counted}, while the working's own days cell says {stated_days}. "
                "The cost of funds and the annualised return are computed on a different period."))
        if typed:
            parts = []
            for number, refs in sorted(typed.items(), key=lambda kv: cell_sort_key(sorted(kv[1], key=cell_sort_key)[0])):
                meaning = bank_figures.get(number)
                note = f" (the bank's {meaning} today)" if meaning else ""
                parts.append(f"{number:f} in {_examples(sorted(refs, key=cell_sort_key), 4)}{note}")
            out.append(_finding(
                wb, sheet, "typed", f"Figures typed into formulas on '{name}'", f"{len(typed)} figures",
                DiffKind.TYPED_CONSTANT,
                "These formulas contain figures typed in by hand, which will not follow when the inputs change: "
                + "; ".join(parts[:6]) + ("; ..." if len(parts) > 6 else "") + "."))
    return out
