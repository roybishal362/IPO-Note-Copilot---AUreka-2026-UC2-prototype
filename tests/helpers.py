"""Builders for synthetic test documents. Every value here is invented for a fictional issuer."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from ipo_note.parse.pdf_text import PageText, PdfText, assign_printed_numbers, usable_char_count


def pdftext(*pages: str, images: list[int] | None = None, sha: str = "0" * 64) -> PdfText:
    """A PdfText built straight from page strings (no PDF file needed)."""
    built = [
        PageText(
            pdf_page=i + 1,
            text=text,
            char_count=usable_char_count(text),
            width=595.0,
            height=842.0,
            rotation=0,
            image_count=(images[i] if images else 0),
        )
        for i, text in enumerate(pages)
    ]
    numbered, gaps, dupes = assign_printed_numbers(built)
    return PdfText(sha256=sha, pages=numbered, gaps=gaps, duplicates=dupes)


@dataclass
class PdfPage:
    lines: list[str] = field(default_factory=list)
    footer: str | None = None
    image_only: bool = False


def write_pdf(path: Path, pages: list[PdfPage]) -> Path:
    from PIL import Image
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    width, height = A4
    for page in pages:
        if page.image_only:
            img = Image.new("RGB", (200, 280), (240, 240, 235))
            c.drawImage(ImageReader(img), 20, 20, width - 40, height - 40)
        else:
            y = height - 60
            for line in page.lines:
                c.setFont("Helvetica", 10)
                c.drawString(50, y, line)
                y -= 14
        if page.footer is not None:
            c.setFont("Helvetica", 9)
            c.drawCentredString(width / 2, 30, page.footer)
        c.showPage()
    c.save()
    return path


def write_xlsx(path: Path, sheets: list[tuple[str, str, dict[str, object]]], defined: dict[str, str] | None = None) -> Path:
    """sheets: (name, state, {cell: value or '=formula'}); state is visible | hidden | veryHidden."""
    from openpyxl import Workbook
    from openpyxl.workbook.defined_name import DefinedName

    wb = Workbook()
    wb.remove(wb.active)
    for name, state, cells in sheets:
        ws = wb.create_sheet(title=name)
        ws.sheet_state = state
        for ref, value in cells.items():
            ws[ref] = value
    for name, ref in (defined or {}).items():
        wb.defined_names[name] = DefinedName(name, attr_text=ref)
    wb.save(path)
    return path


def write_docx(path: Path, paragraphs: list[str], table: list[list[str]] | None = None, *, merge_first_row: bool = False) -> Path:
    from docx import Document

    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    if table:
        t = doc.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                t.cell(r, c).text = value
        if merge_first_row:
            t.cell(0, 0).merge(t.cell(0, len(table[0]) - 1))
    doc.save(str(path))
    return path


def write_pptx(path: Path, slides: list[list[str]], *, table: list[list[str]] | None = None, grouped: list[str] | None = None) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    layout = prs.slide_layouts[6]
    for i, lines in enumerate(slides):
        slide = prs.slides.add_slide(layout)
        for j, line in enumerate(lines):
            box = slide.shapes.add_textbox(Inches(0.5), Inches(0.5 + j * 0.6), Inches(8), Inches(0.5))
            box.text_frame.text = line
        if i == 0 and table:
            shape = slide.shapes.add_table(len(table), len(table[0]), Inches(0.5), Inches(3), Inches(8), Inches(1.5))
            for r, row in enumerate(table):
                for c, value in enumerate(row):
                    shape.table.cell(r, c).text = value
        if i == 0 and grouped:
            group = slide.shapes.add_group_shape()
            for k, text in enumerate(grouped):
                box = group.shapes.add_textbox(Inches(0.5), Inches(5 + k * 0.4), Inches(4), Inches(0.4))
                box.text_frame.text = text
    prs.save(str(path))
    return path


def zip_bytes(members: list[tuple[str, bytes]], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as zf:
        for name, data in members:
            zf.writestr(name, data)
    return buffer.getvalue()
