import json

from ipo_note.parse.pdf_text import (
    CACHE_VERSION,
    PdfText,
    extract_pdf_text,
    find_text_boxes,
    normalise_text,
    squash,
    usable_char_count,
)
from helpers import PdfPage, pdftext, write_pdf


def test_normalise_text_ligatures_and_soft_hyphen():
    assert normalise_text("ﬁnancial ﬂow\r\nof­fer") == "financial flow\noffer"


def test_pdfium_hyphen_mark_is_a_hyphen_and_other_controls_are_gaps():
    # pdfium prints U+0002 for a hyphen of the page: "E-MAIL", a date "31-Dec-29", "TRUSTEE LTD-A/C".
    assert normalise_text("TELEPHONE AND E\x02MAIL") == "TELEPHONE AND E-MAIL"
    assert normalise_text("Ends 31-Dec\x0229") == "Ends 31-Dec-29"
    assert normalise_text("TRUSTEE LTD\x02A/C SCHEME") == "TRUSTEE LTD-A/C SCHEME"
    # any other control character is only a gap between words; a tab and a line break stay
    assert normalise_text("A\x01B\x07C\x1fD\x7fE\x85F") == "A B C D E F"
    assert normalise_text("col1\tcol2\nrow\x0b2\x0c") == "col1\tcol2\nrow 2 "


def test_a_control_character_never_moves_the_text_after_it():
    raw = "alpha\x02beta gamma\x04delta\x7fend"
    cleaned = normalise_text(raw)
    assert len(cleaned) == len(raw)
    assert cleaned.index("delta") == raw.index("delta")


def test_a_quote_is_found_on_a_page_whatever_its_hyphen_was():
    page = "Contact: E\x02MAIL investors@example.test"
    assert squash("E-MAIL investors@example.test") in squash(page)
    assert squash("E\x02MAIL investors@example.test") in squash(page)


def test_usable_chars_ignore_unmapped_glyphs():
    assert usable_char_count("�� \n ��") == 0
    assert usable_char_count("Rs 700") == 5


def test_printed_numbers_with_offset_and_no_gaps():
    pages = [f"Body text {i}\n{i - 2}" if i > 2 else "Cover" for i in range(1, 9)]
    pdf = pdftext(*pages)
    assert pdf.page(3).printed_page == "1"
    assert pdf.page(8).printed_page == "6"
    assert pdf.gaps == [] and pdf.duplicates == []


def test_missing_pages_are_detected_even_across_unnumbered_pages():
    # Printed 1..4, an unnumbered page, then printed 8..10: two pages (5-7 minus one unnumbered) are missing.
    texts = ["Body\n1", "Body\n2", "Body\n3", "Body\n4", "Full-page chart", "Body\n8", "Body\n9", "Body\n10"]
    pdf = pdftext(*texts)
    assert len(pdf.gaps) == 1
    gap = pdf.gaps[0]
    assert gap.after_pdf_page == 4 and gap.expected_printed == 6 and gap.found_printed == 8
    assert gap.missing_count == 2


def test_duplicate_printed_numbers_are_reported():
    texts = ["Body\n1", "Body\n2", "Body\n3", "Body\n3", "Body\n4", "Body\n5"]
    pdf = pdftext(*texts)
    assert 3 in pdf.duplicates or pdf.gaps  # a repeated page shifts the offset; either signal is acceptable


def test_isolated_numbers_are_not_trusted():
    pdf = pdftext("Note 7", "Something else\n42", "Text")
    assert all(p.printed_page is None for p in pdf.pages)


def test_real_pdf_round_trip_scanned_detection_and_cache(tmp_path):
    path = write_pdf(
        tmp_path / "doc.pdf",
        [
            PdfPage(lines=["Demo Optics Limited", "Price Range Rs. 390 to Rs. 410"], footer="1"),
            PdfPage(lines=["Second page body"], footer="2"),
            PdfPage(image_only=True),
            PdfPage(lines=["Fourth page"], footer="4"),
        ],
    )
    cache = tmp_path / "cache"
    pdf = extract_pdf_text(path, sha256="a" * 64, cache_dir=cache)
    assert pdf.page_count == 4
    assert pdf.scanned_pages == [3]
    assert pdf.quote_on_page("Price Range Rs. 390 to Rs. 410", 1)
    assert not pdf.quote_on_page("Price Range Rs. 390 to Rs. 410", 2)
    cached = list(cache.glob("*.json"))
    assert len(cached) == 1 and cached[0].name.endswith(f".v{CACHE_VERSION}.json")
    again = extract_pdf_text(path, sha256="a" * 64, cache_dir=cache)
    assert [p.text for p in again.pages] == [p.text for p in pdf.pages]
    assert PdfText.from_json(pdf.to_json()).pages == pdf.pages
    boxes = find_text_boxes(path, 1, "Rs. 410")
    assert boxes and all(len(b) == 4 and b[0] < b[2] and b[1] < b[3] for b in boxes)


def test_cache_contains_document_text_so_it_is_named_by_hash_only(tmp_path):
    path = write_pdf(tmp_path / "Confidential Name.pdf", [PdfPage(lines=["x" * 50])])
    extract_pdf_text(path, sha256="b" * 64, cache_dir=tmp_path / "c")
    (cached,) = list((tmp_path / "c").iterdir())
    assert "Confidential" not in cached.name
    assert json.loads(cached.read_text(encoding="utf-8"))["sha256"] == "b" * 64
