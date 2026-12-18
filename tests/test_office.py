from decimal import Decimal

from ipo_note.ingest.office import list_sheets, read_docx_text, read_pptx_text, read_visible_workbook
from helpers import write_docx, write_pptx, write_xlsx

HIDDEN_VALUE = "DEMO-HIDDEN-SALARY-ROW"  # a demo marker; it must never come back from the reader


def test_hidden_and_very_hidden_sheets_are_skipped_unread(tmp_path):
    path = write_xlsx(
        tmp_path / "book.xlsx",
        [
            ("Summary", "visible", {"A1": "Issue size", "B1": 852.5, "A2": "Shared text"}),
            ("HR Data", "hidden", {"A1": HIDDEN_VALUE, "B1": 123456}),
            ("Secret Two", "veryHidden", {"A1": HIDDEN_VALUE + "-2"}),
        ],
    )
    states = {s.name: s.state for s in list_sheets(path)}
    assert states == {"Summary": "visible", "HR Data": "hidden", "Secret Two": "veryHidden"}
    book = read_visible_workbook(path)
    assert set(book.sheets) == {"Summary"}
    assert {s.name for s in book.skipped} == {"HR Data", "Secret Two"}
    assert book.value("Summary", "A1") == "Issue size"
    assert book.value("Summary", "B1") == Decimal("852.5")
    everything = repr(book.sheets)
    assert HIDDEN_VALUE not in everything and "123456" not in everything


def test_visible_formula_into_hidden_sheet_is_redacted(tmp_path):
    path = write_xlsx(
        tmp_path / "book.xlsx",
        [
            ("Summary", "visible", {"A1": "=HR!A1", "A2": "=SUM(Pay)", "A3": "=B5*2", "A4": "='Data 2'!B2", "A5": "=SUM(Summary:HR!C1)"}),
            ("HR", "hidden", {"A1": HIDDEN_VALUE}),
            ("Data 2", "veryHidden", {"B2": 7}),
        ],
        defined={"Pay": "HR!$A$1:$A$9"},
    )
    book = read_visible_workbook(path)
    cells = book.sheets["Summary"]
    assert cells["A3"].formula == "B5*2"
    for ref in ("A1", "A2", "A4", "A5"):
        assert cells[ref].kind == "redacted" and cells[ref].value is None and cells[ref].formula is None
    assert book.redacted_cells == 4


def test_docx_text_in_body_order_with_merged_cells(tmp_path):
    path = write_docx(
        tmp_path / "note.docx",
        ["Executive summary", "Second paragraph"],
        table=[["Merged heading", "x", "y"], ["Revenue", "362.65", "300.10"]],
        merge_first_row=True,
    )
    blocks = read_docx_text(path)
    assert blocks[0] == "Executive summary"
    assert "Merged heading x y" in blocks[2] or blocks[2].startswith("Merged heading")
    assert blocks[2].count("Merged heading") == 1  # merged cells are not repeated
    assert blocks[3] == "Revenue | 362.65 | 300.10"


def test_pptx_text_includes_tables_and_groups(tmp_path):
    path = write_pptx(
        tmp_path / "deck.pptx",
        [["Capital market exposure (demo)", "As on 30-Sep-2026"], ["Second slide"]],
        table=[["Limit", "Utilised"], ["Direct", "12.5%"]],
        grouped=["Grouped note one", "Grouped note two"],
    )
    slides = read_pptx_text(path)
    assert len(slides) == 2
    first = slides[0]
    assert "Capital market exposure (demo)" in first
    assert "Direct | 12.5%" in first
    assert "Grouped note one" in first and "Grouped note two" in first
    assert slides[1] == ["Second slide"]
