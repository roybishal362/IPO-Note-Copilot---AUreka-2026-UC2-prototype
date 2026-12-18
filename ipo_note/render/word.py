"""What the Word documents share: page set-up, headings, tables, and the PDF that Word exports from the file.

The investment-committee note and the exception report are built on this, so they look like one product and the
fixes (fixed column widths, repeated header rows, rows that do not split across pages) are made once.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from docx.table import Table, _Cell

from ipo_note.ingest.pii import mask

NAVY = RGBColor(0x1F, 0x3A, 0x5F)
GREY = RGBColor(0x66, 0x66, 0x66)
RED = RGBColor(0xB0, 0x1E, 0x1E)
WHITE = RGBColor(255, 255, 255)
SEVERITY_FILL = {"critical": "F4CCCC", "major": "FCE5CD", "minor": "FFF2CC", "info": "EEEEEE"}


def shade(cell: _Cell, hex_fill: str) -> None:
    props = cell._tc.get_or_add_tcPr()
    fill = OxmlElement("w:shd")
    fill.set(qn("w:val"), "clear")
    fill.set(qn("w:color"), "auto")
    fill.set(qn("w:fill"), hex_fill)
    props.append(fill)


def runs(paragraph, text: str, *, bold: bool = False, italic: bool = False, size: float | None = None,
         color: RGBColor | None = None):
    """Add text to a paragraph. Personal data in quoted passages is masked on the way in."""
    run = paragraph.add_run(mask(text))
    run.bold, run.italic = bold, italic
    if size:
        run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = color
    return run


def add_field(paragraph, instruction: str) -> None:
    for kind, text in (("begin", None), (None, instruction), ("end", None)):
        run = paragraph.add_run()
        run.font.size = Pt(8)
        if kind:
            mark = OxmlElement("w:fldChar")
            mark.set(qn("w:fldCharType"), kind)
            run._r.append(mark)
        else:
            code = OxmlElement("w:instrText")
            code.set(qn("xml:space"), "preserve")
            code.text = text
            run._r.append(code)


def _row_flag(row, tag: str) -> None:
    props = row._tr.get_or_add_trPr()
    flag = OxmlElement(tag)
    flag.set(qn("w:val"), "true")
    props.append(flag)


class WordDoc:
    """An A4 document with a running header and a footer that carries the run id and 'page n of m'.

    Every title, heading, paragraph and table is also kept in ``blocks``, as the document shows it (personal data
    masked the same way), so a screen can show the very content the Word file holds without reading the file back."""

    def __init__(self, *, header: str, footer: str, landscape: bool = False):
        self.doc: DocxDocument = Document()
        self.blocks: list[dict[str, object]] = []
        section = self.doc.sections[0]
        if landscape:
            section.orientation = WD_ORIENT.LANDSCAPE
            section.page_width, section.page_height = Cm(29.7), Cm(21.0)
        else:
            section.orientation = WD_ORIENT.PORTRAIT
            section.page_width, section.page_height = Cm(21.0), Cm(29.7)
        section.left_margin = section.right_margin = Cm(1.8)
        section.top_margin = section.bottom_margin = Cm(1.8)
        normal = self.doc.styles["Normal"]
        normal.font.name, normal.font.size = "Calibri", Pt(9.5)
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")
        normal.paragraph_format.space_after = Pt(3)
        runs(section.header.paragraphs[0], header, size=8, color=GREY)
        foot = section.footer.paragraphs[0]
        foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
        runs(foot, f"{footer} · page ", size=8, color=GREY)
        add_field(foot, "PAGE")
        runs(foot, " of ", size=8, color=GREY)
        add_field(foot, "NUMPAGES")
        self.width_cm = (29.7 if landscape else 21.0) - 3.6

    def title(self, text: str) -> None:
        p = self.doc.add_paragraph()
        runs(p, text, bold=True, size=16, color=NAVY)
        self.blocks.append({"type": "title", "text": mask(text)})

    def heading(self, text: str, *, upper: bool = True) -> None:
        self.blocks.append({"type": "heading", "text": mask(text)})
        p = self.doc.add_paragraph()
        p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(10), Pt(3)
        p.paragraph_format.keep_with_next = True
        runs(p, text.upper() if upper else text, bold=True, size=10.5, color=NAVY)
        border = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        for k, v in (("val", "single"), ("sz", "6"), ("space", "1"), ("color", "1F3A5F")):
            bottom.set(qn(f"w:{k}"), v)
        border.append(bottom)
        p._p.get_or_add_pPr().append(border)

    def para(self, text: str, *, keep_next: bool = False, **kw) -> None:
        self.blocks.append({"type": "para", "text": mask(text), "bold": bool(kw.get("bold")),
                            "italic": bool(kw.get("italic")), "muted": kw.get("color") == GREY})
        p = self.doc.add_paragraph()
        p.paragraph_format.keep_with_next = keep_next
        runs(p, text, **kw)

    def table(self, header: list[str] | None, widths: list[float], rows: list[list[str]],
              fills: dict[tuple[int, int], str] | None = None, bold_first: bool = False,
              keep_together: bool = False) -> Table:
        self.blocks.append({"type": "table", "header": [mask(h) for h in header] if header else None,
                            "rows": [[mask(c) for c in row] for row in rows], "widths": list(widths),
                            "fills": [[r, c, colour] for (r, c), colour in sorted((fills or {}).items())],
                            "bold_first": bold_first})
        t = self.doc.add_table(rows=0, cols=len(widths))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        if header:
            cells = t.add_row().cells
            for i, text in enumerate(header):
                cells[i].text = ""
                runs(cells[i].paragraphs[0], text, bold=True, size=8.5, color=WHITE)
                shade(cells[i], "1F3A5F")
            _row_flag(t.rows[0], "w:tblHeader")
        for r_index, row in enumerate(rows):
            cells = t.add_row().cells
            for c_index, text in enumerate(row):
                cells[c_index].text = ""
                para = cells[c_index].paragraphs[0]
                para.paragraph_format.space_after = Pt(1)
                runs(para, text, bold=bold_first and c_index == 0, size=8.5)
            for (ri, ci), colour in (fills or {}).items():
                if ri == r_index:
                    shade(cells[ci], colour)
        grid = t._tbl.tblGrid
        for i, col in enumerate(grid.findall(qn("w:gridCol"))):
            col.set(qn("w:w"), str(int(widths[i] * 567)))  # twips: the width Word honours when the layout is fixed
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
            _row_flag(row, "w:cantSplit")
        if keep_together:  # every row but the last stays on the page with the row after it
            for row in t.rows[:-1]:
                for cell in row.cells:
                    for para in cell.paragraphs:
                        para.paragraph_format.keep_with_next = True
        self.doc.add_paragraph().paragraph_format.space_after = Pt(2)
        return t


@dataclass(frozen=True)
class PdfExport:
    pdf: Path | None
    pages: int | None
    note: str


def export_pdf(docx: Path) -> PdfExport:
    """Have Word open the file, refresh its page fields and export a PDF beside it. The .docx stays as it is if Word
    is not there or fails: the caller gets the reason, not an exception."""
    try:
        import pythoncom  # type: ignore[import-untyped]
        import win32com.client as client  # type: ignore[import-untyped]
    except ImportError:
        return PdfExport(None, None, "PDF not made: Word automation is not available on this machine")
    target = docx.with_suffix(".pdf")
    pythoncom.CoInitialize()
    word = None
    try:
        word = client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        doc = word.Documents.Open(str(docx.resolve()), ReadOnly=False, AddToRecentFiles=False)
        doc.Fields.Update()
        doc.Repaginate()
        pages = int(doc.ComputeStatistics(2))  # wdStatisticPages
        doc.Save()
        doc.ExportAsFixedFormat(str(target.resolve()), 17)  # wdExportFormatPDF
        doc.Close(False)
    except Exception as exc:  # noqa: BLE001 - COM raises its own error types
        return PdfExport(None, None, f"PDF not made: {type(exc).__name__}: {exc}")
    finally:
        if word is not None:
            try:
                word.Quit()
            except Exception:  # noqa: BLE001
                pass
        pythoncom.CoUninitialize()
    return PdfExport(target, pages, f"{pages} pages")
