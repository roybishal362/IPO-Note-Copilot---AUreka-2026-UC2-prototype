"""Readers for Office files that respect the data rules.

Workbooks are read straight from their XML parts so that hidden and very-hidden sheets are never parsed:
only visible sheets are opened, and shared strings used solely by hidden sheets are discarded while
streaming, never stored. A visible cell whose formula points into a hidden sheet (directly or through a
defined name) would carry hidden data in its cached value, so such cells are redacted: value and formula
are dropped and only the fact of the redaction is kept. Word and PowerPoint files are read for their text
in document order.
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET

_M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


@dataclass(frozen=True)
class SheetInfo:
    name: str
    state: str  # visible | hidden | veryHidden
    part: str  # zip member name of the worksheet XML

    @property
    def visible(self) -> bool:
        return self.state == "visible"


@dataclass(frozen=True)
class Cell:
    ref: str
    value: Decimal | str | bool | None
    formula: str | None
    kind: str  # n | s | str | inlineStr | b | e


@dataclass
class VisibleWorkbook:
    sheets: dict[str, dict[str, Cell]]
    skipped: list[SheetInfo] = field(default_factory=list)
    redacted_cells: int = 0  # visible cells whose formulas referred to hidden sheets

    def value(self, sheet: str, ref: str):
        cell = self.sheets.get(sheet, {}).get(ref)
        return None if cell is None else cell.value


def _q(tag: str, ns: str = _M) -> str:
    return f"{{{ns}}}{tag}"


def list_sheets(path: Path) -> list[SheetInfo]:
    with zipfile.ZipFile(path) as zf:
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target", "") for rel in rels.findall(_q("Relationship", _PKG))}
    sheets: list[SheetInfo] = []
    container = workbook.find(_q("sheets"))
    for node in container if container is not None else []:
        target = targets.get(node.get(_q("id", _R)), "")
        part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
        sheets.append(SheetInfo(name=node.get("name", ""), state=node.get("state", "visible"), part=part))
    return sheets


def _defined_names(zf: zipfile.ZipFile) -> dict[str, str]:
    workbook = ET.fromstring(zf.read("xl/workbook.xml"))
    container = workbook.find(_q("definedNames"))
    return {node.get("name", ""): node.text or "" for node in (container if container is not None else [])}


def _hidden_reference_pattern(hidden: list[SheetInfo], defined: dict[str, str]) -> re.Pattern[str] | None:
    """Matches a formula that reads a hidden sheet, directly or through a defined name."""
    if not hidden:
        return None
    sheet_refs = []
    for sheet in hidden:
        name = re.escape(sheet.name)
        quoted = re.escape(sheet.name.replace("'", "''"))
        sheet_refs.append(rf"(?:'{quoted}'|(?<![\w.]){name})!")
    direct = re.compile("|".join(sheet_refs), re.IGNORECASE)
    tainted = [n for n, ref in defined.items() if n and direct.search(ref)]
    parts = sheet_refs + [rf"(?<![\w.]){re.escape(n)}(?![\w(])" for n in tainted]
    # A 3-D reference (Sheet1:Sheet4!A1) can span a hidden sheet whatever its name: redact it too.
    parts.append(r"(?:'[^']+:[^']+'|(?<![\w.])[\w.]+:[\w.]+)!")
    return re.compile("|".join(parts), re.IGNORECASE)


def _iter_cells(zf: zipfile.ZipFile, part: str):
    with zf.open(part) as handle:
        for _event, elem in ET.iterparse(handle, events=("end",)):
            if elem.tag == _q("c"):
                yield elem
                elem.clear()


def _shared_strings(zf: zipfile.ZipFile, needed: set[int]) -> dict[int, str]:
    """Stream sharedStrings.xml and keep only the entries that visible sheets reference."""
    if not needed or "xl/sharedStrings.xml" not in zf.namelist():
        return {}
    kept: dict[int, str] = {}
    index = 0
    with zf.open("xl/sharedStrings.xml") as handle:
        for _event, elem in ET.iterparse(handle, events=("end",)):
            if elem.tag == _q("si"):
                if index in needed:
                    kept[index] = "".join(t.text or "" for t in elem.iter(_q("t")))
                index += 1
                elem.clear()
    return kept


def _number(text: str | None) -> Decimal | None:
    if text is None:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def read_visible_workbook(path: Path) -> VisibleWorkbook:
    sheets = list_sheets(path)
    visible = [s for s in sheets if s.visible]
    skipped = [s for s in sheets if not s.visible]
    redacted = 0
    with zipfile.ZipFile(path) as zf:
        hidden_ref = _hidden_reference_pattern(skipped, _defined_names(zf))
        needed: set[int] = set()
        for sheet in visible:
            for cell in _iter_cells(zf, sheet.part):
                if cell.get("t") == "s":
                    v = cell.find(_q("v"))
                    if v is not None and v.text and v.text.isdigit():
                        needed.add(int(v.text))
        strings = _shared_strings(zf, needed)
        result: dict[str, dict[str, Cell]] = {}
        for sheet in visible:
            cells: dict[str, Cell] = {}
            for cell in _iter_cells(zf, sheet.part):
                ref = cell.get("r", "")
                kind = cell.get("t", "n")
                v = cell.find(_q("v"))
                f = cell.find(_q("f"))
                raw = v.text if v is not None else None
                value: Decimal | str | bool | None
                if kind == "s":
                    value = strings.get(int(raw)) if raw and raw.isdigit() else None
                elif kind == "inlineStr":
                    value = "".join(t.text or "" for t in cell.iter(_q("t")))
                elif kind == "b":
                    value = raw == "1"
                elif kind in ("str", "e"):
                    value = raw
                else:
                    value = _number(raw)
                formula = f.text if f is not None and f.text else None
                if formula and hidden_ref is not None and hidden_ref.search(formula):
                    redacted += 1
                    cells[ref] = Cell(ref=ref, value=None, formula=None, kind="redacted")
                    continue
                if value is None and formula is None:
                    continue
                cells[ref] = Cell(ref=ref, value=value, formula=formula, kind=kind)
            result[sheet.name] = cells
    return VisibleWorkbook(sheets=result, skipped=skipped, redacted_cells=redacted)


@dataclass(frozen=True)
class DocxTable:
    """One table of a Word document: its cell texts by row, and the paragraph printed just before it."""

    index: int
    heading: str
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class DocxContent:
    paragraphs: tuple[str, ...]
    tables: tuple[DocxTable, ...]
    blocks: tuple[str, ...]  # paragraphs and table rows in body order


def _row_cells(row) -> list[str]:  # type: ignore[no-untyped-def]
    """The texts of one table row. A cell merged across columns is reported by python-docx once per column it
    spans; it is kept once. Two neighbouring cells that merely hold the same value are both kept (a financial
    table often repeats a figure in two periods)."""
    cells: list[str] = []
    previous = None
    for cell in row.cells:
        if previous is not None and cell._tc is previous:  # noqa: SLF001 - the only way to see a span
            continue
        previous = cell._tc  # noqa: SLF001
        cells.append(" ".join(cell.text.split()))
    return cells


def read_docx(path: Path) -> DocxContent:
    """Paragraphs and tables in body order."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(str(path))
    paragraphs: list[str] = []
    tables: list[DocxTable] = []
    blocks: list[str] = []
    heading = ""
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = " ".join(Paragraph(child, document).text.split())
            if text:
                paragraphs.append(text)
                blocks.append(text)
                heading = text
        elif tag == "tbl":
            rows = []
            for row in Table(child, document).rows:
                cells = _row_cells(row)
                if any(cells):
                    rows.append(tuple(cells))
                    blocks.append(" | ".join(cells))
            tables.append(DocxTable(index=len(tables), heading=heading, rows=tuple(rows)))
    return DocxContent(paragraphs=tuple(paragraphs), tables=tuple(tables), blocks=tuple(blocks))


def read_docx_text(path: Path) -> list[str]:
    """Paragraphs and table rows in body order (tables flattened to ' | '-separated rows)."""
    return list(read_docx(path).blocks)


def read_pptx_text(path: Path) -> list[list[str]]:
    """Text per slide, including tables and grouped shapes."""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def walk(shapes, out: list[str]) -> None:
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                walk(shape.shapes, out)
            elif getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    out.append(" | ".join(" ".join(c.text.split()) for c in row.cells))
            elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                text = " ".join(shape.text_frame.text.split())
                if text:
                    out.append(text)

    slides: list[list[str]] = []
    for slide in Presentation(str(path)).slides:
        lines: list[str] = []
        walk(slide.shapes, lines)
        slides.append(lines)
    return slides
