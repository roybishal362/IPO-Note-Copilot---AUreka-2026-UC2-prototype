"""The documents a run is reconciled against: the bank's own working and note, and its exposure deck.

They are restricted (answer keys, earlier outputs) or internal documents. Code on this machine reads them; no
model ever sees them, and nothing read from them is written into the repository. Workbooks are read through the
visible-sheet reader, so hidden sheets are never opened.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from ipo_note.ingest.office import Cell, DocxTable, VisibleWorkbook, read_docx, read_pptx_text, read_visible_workbook
from ipo_note.reconcile.formula import CellRef, Evaluator, col_letters, col_number


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


@dataclass
class ReferenceWorkbook:
    doc_id: str
    book: VisibleWorkbook
    computed: set[CellRef] = field(default_factory=set)  # formulas saved without a result, evaluated here

    @classmethod
    def read(cls, doc_id: str, path: Path) -> ReferenceWorkbook:
        workbook = cls(doc_id, read_visible_workbook(path))
        workbook.fill_unstored_results()
        return workbook

    def fill_unstored_results(self) -> None:
        """A file saved by a program that does not calculate (a script, some converters) keeps its formulas but not
        their results. Those results are computed with the product's own evaluator, which reads the formulas as
        written, and the cells are listed in `computed`; a formula it cannot evaluate stays blank."""
        missing = [CellRef(sheet, ref) for sheet, cells in self.book.sheets.items() for ref, c in cells.items()
                   if c.formula and c.value is None and c.kind != "e"]
        if not missing:
            return
        evaluator = Evaluator(self.formula, self.value)
        results = {at: evaluator.evaluate(at, {}) for at in missing}
        for at, result in results.items():
            if result is not None:
                cell = self.book.sheets[at.sheet][at.ref]
                self.book.sheets[at.sheet][at.ref] = dataclasses.replace(cell, value=result, kind="n")
                self.computed.add(at)

    def sheet_name(self, wanted: str) -> str | None:
        """The workbook's own spelling of a sheet name (sheet names often carry a trailing space)."""
        if wanted in self.book.sheets:
            return wanted
        matches = [name for name in self.book.sheets if _squash(name) == _squash(wanted)]
        return matches[0] if len(matches) == 1 else None

    def resolve(self, at: CellRef) -> CellRef | None:
        sheet = self.sheet_name(at.sheet)
        return None if sheet is None else CellRef(sheet, at.ref)

    def cell(self, at: CellRef) -> Cell | None:
        return self.book.sheets.get(at.sheet, {}).get(at.ref)

    def value(self, at: CellRef) -> Decimal | str | bool | None:
        cell = self.cell(at)
        if cell is None or cell.kind == "redacted":
            return None
        return cell.value

    def formula(self, at: CellRef) -> str | None:
        cell = self.cell(at)
        return None if cell is None else cell.formula

    def row_label(self, at: CellRef, *, max_distance: int = 6) -> str | None:
        """The nearest text to the left of a cell on its row: what the template calls the value."""
        sheet = self.book.sheets.get(at.sheet, {})
        for col in range(at.column - 1, max(0, at.column - 1 - max_distance), -1):
            cell = sheet.get(f"{col_letters(col)}{at.row}")
            if cell is not None and isinstance(cell.value, str) and cell.value.strip() and cell.kind != "e":
                return " ".join(cell.value.split())
        return None

    def row_labels(self, at: CellRef, *, max_distance: int = 8) -> list[str]:
        """Every text to the left of a cell on its row, nearest first (a label and its narration, say)."""
        sheet = self.book.sheets.get(at.sheet, {})
        found = []
        for col in range(at.column - 1, max(0, at.column - 1 - max_distance), -1):
            cell = sheet.get(f"{col_letters(col)}{at.row}")
            if cell is not None and isinstance(cell.value, str) and cell.value.strip() and cell.kind != "e":
                found.append(" ".join(cell.value.split()))
        return found

    def cells(self) -> list[tuple[CellRef, Cell]]:
        return [(CellRef(sheet, ref), cell) for sheet, cells in self.book.sheets.items() for ref, cell in cells.items()]


@dataclass
class ReferenceNote:
    doc_id: str
    paragraphs: tuple[str, ...]
    tables: tuple[DocxTable, ...]

    @classmethod
    def read(cls, doc_id: str, path: Path) -> ReferenceNote:
        content = read_docx(path)
        return cls(doc_id, content.paragraphs, content.tables)

    def find_table(self, header: Sequence[str] = (), heading: str | None = None) -> DocxTable | None:
        """The first table whose first row matches every header pattern and whose heading matches `heading`."""
        for table in self.tables:
            if not table.rows:
                continue
            first = table.rows[0]
            if header and not all(any(re.search(p, c, re.IGNORECASE) for c in first) for p in header):
                continue
            if heading and not re.search(heading, table.heading, re.IGNORECASE):
                continue
            return table
        return None

    @property
    def text(self) -> str:
        rows = [" | ".join(r) for t in self.tables for r in t.rows]
        return "\n".join([*self.paragraphs, *rows])


@dataclass
class ReferenceDeck:
    doc_id: str
    slides: tuple[tuple[str, ...], ...]

    @classmethod
    def read(cls, doc_id: str, path: Path) -> ReferenceDeck:
        return cls(doc_id, tuple(tuple(s) for s in read_pptx_text(path)))

    @property
    def text(self) -> str:
        return "\n".join(line for slide in self.slides for line in slide)


@dataclass
class SourcePages:
    """A source document's text by PDF page, for finding where (or whether) a reference value is printed."""

    doc_id: str
    label: str
    pages: tuple[str, ...]


@dataclass
class ReferenceSet:
    working: ReferenceWorkbook | None = None
    note: ReferenceNote | None = None
    deck: ReferenceDeck | None = None
    sources: Sequence[SourcePages] = field(default_factory=tuple)

    @property
    def empty(self) -> bool:
        return self.working is None and self.note is None and self.deck is None

    @property
    def doc_ids(self) -> tuple[str, ...]:
        return tuple(d.doc_id for d in (self.working, self.note, self.deck) if d is not None)


def cell_sort_key(ref: CellRef) -> tuple[str, int, int]:
    return ref.sheet, ref.row, ref.column


__all__ = ["CellRef", "ReferenceDeck", "ReferenceNote", "ReferenceSet", "ReferenceWorkbook", "SourcePages",
           "cell_sort_key", "col_letters", "col_number"]


_SOURCE_NAMES = {"rhp": "the RHP", "drhp": "the DRHP", "prospectus": "the prospectus",
                 "nse_issue_information": "the exchange's issue information",
                 "nse_post_anchor_parameters": "the post-anchor parameters",
                 "anchor_allocation_letter": "the anchor letter", "price_band_advertisement": "the price band ads",
                 "rating_rationale": "the rating rationale", "investment_policy": "the investment policy"}
_SOURCE_TYPES = ("rhp", "drhp", "prospectus", "nse_issue_information", "nse_post_anchor_parameters",
                 "anchor_allocation_letter", "price_band_advertisement", "rating_rationale", "investment_policy")


def load_reference_set(records: Sequence[object], root: Path, cache_dir: Path) -> ReferenceSet:
    """The reference documents registered in a pack, and the source PDFs' text for value searches.

    When a pack holds several documents of one reference type, the newest registration is used and the choice is
    the registry's (gate G0 confirms reference documents before they are used)."""
    from ipo_note.parse.pdf_text import extract_pdf_text
    from ipo_note.records import DocType, DocumentRecord

    docs = [r for r in records if isinstance(r, DocumentRecord)]

    def latest(doc_type: DocType) -> DocumentRecord | None:
        found = [r for r in docs if r.doc_type is doc_type]
        return sorted(found, key=lambda r: r.ingested_at)[-1] if found else None

    refs = ReferenceSet()
    if (work := latest(DocType.REFERENCE_WORKING)) is not None and work.file_name.lower().endswith((".xlsx", ".xlsm")):
        refs.working = ReferenceWorkbook.read(work.doc_id, root / work.relative_path)
    if (note := latest(DocType.REFERENCE_NOTE)) is not None and note.file_name.lower().endswith(".docx"):
        refs.note = ReferenceNote.read(note.doc_id, root / note.relative_path)
    if (deck := latest(DocType.EXPOSURE_REPORT)) is not None and deck.file_name.lower().endswith(".pptx"):
        refs.deck = ReferenceDeck.read(deck.doc_id, root / deck.relative_path)
    sources = []
    for record in docs:
        if record.doc_type.value not in _SOURCE_TYPES or not record.file_name.lower().endswith(".pdf"):
            continue
        pdf = extract_pdf_text(root / record.relative_path, sha256=record.sha256, cache_dir=cache_dir / "pages")
        sources.append(SourcePages(record.doc_id, _SOURCE_NAMES.get(record.doc_type.value, record.doc_type.value),
                                   tuple(page.text for page in pdf.pages)))
    refs.sources = tuple(sources)
    return refs
