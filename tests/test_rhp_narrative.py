"""The issuer's own account of itself: business overview, strengths, strategies, risk factors and industry outlook,
quoted with their pages. Tested both ways the reader works: by the shape of the lines (a page string, no fonts) and by
the bold face of the headings (a real PDF)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from ipo_note.extract.base import TextIndex
from ipo_note.extract.rhp import extract_rhp
from ipo_note.extract.rhp_narrative import (_ENDS, _FORWARD, _tabley, build_blocks, clip, section_lines,
                                            sentences)
from ipo_note.extract.rhp_sections import locate_sections
from ipo_note.parse.pdf_text import bold_lines, extract_pdf_text, line_key, squash
from ipo_note.records import FieldStatus
from fixtures_rhp import BOLD_LINES, OUR_BUSINESS, demo_rhp_pages
from helpers import pdftext

NARRATIVE = ("rhp.business_overview", "rhp.strengths", "rhp.strategies", "rhp.risk_factors", "rhp.industry_outlook",
             "rhp.industry_report")


def run(replace=None, drop=()):
    index = TextIndex.build("RHP-demo", pdftext(*demo_rhp_pages(replace, drop=drop)), drop_boilerplate=False)
    return extract_rhp(index), index


def listed(x, field_id):
    rows = sorted(((int(r.row_label), r) for r in x.records.values() if r.field_id == field_id and r.value is not None),
                  key=lambda item: item[0])
    return [r.value for _, r in rows]


@pytest.fixture(scope="module")
def shape():
    return run()


# ------------------------------------------------------------------------------------------ by the shape of the lines


def test_overview_is_the_opening_paragraphs_without_disclaimer_or_caption(shape):
    x, _ = shape
    paragraphs = listed(x, "rhp.business_overview")
    assert len(paragraphs) == 2
    assert paragraphs[0].startswith("We design and manufacture precision optical lenses, lens assemblies")
    assert paragraphs[0].endswith("houses our lens-grinding, polishing, coating and assembly lines.")
    assert paragraphs[1].endswith("₹2,880.60 million in Fiscal 2026.")
    assert not any("forward-looking" in p or "map below" in p for p in paragraphs)


def test_strengths_and_strategies_are_the_headings_under_their_titles(shape):
    x, _ = shape
    # By shape alone a heading that ends with a full stop reads as a sentence, so the third strength is missed: the
    # records say how they were read, and the bold-face reading below finds it
    assert listed(x, "rhp.strengths") == ["In-house design and coating capability across the optical value chain",
                                          "Long-standing relationships with defence and industrial customers"]
    assert listed(x, "rhp.strategies") == ["Expand coating capacity at our Pune facility",
                                           "Grow exports to Europe and South-East Asia"]
    strength = x.records["rhp.strengths#1"]
    assert strength.evidence_confidence == 0.8 and "shape of the lines" in strength.note


def test_a_table_title_and_header_are_never_list_items(shape):
    x, _ = shape
    values = listed(x, "rhp.strengths") + listed(x, "rhp.strategies")
    assert not any(v.startswith(("Revenue from repeat", "Particulars", "Share of revenue")) for v in values)


def test_risk_factors_are_numbered_in_sequence_and_a_jump_is_not_a_risk(shape):
    x, _ = shape
    risks = listed(x, "rhp.risk_factors")
    assert [r[:30] for r in risks] == ["We depend on a few customers i", "All our manufacturing takes pl",
                                       "We import a part of our optica"]
    assert risks[0].endswith("and the loss of any of them could reduce our revenue and profitability.")  # two lines
    assert "rhp.risk_factors#12" not in x.records  # "12." follows "3.": not the fourth risk factor


def test_outlook_keeps_indian_forecasts_and_drops_trends_global_and_passing_mentions(shape):
    x, _ = shape
    outlook = listed(x, "rhp.industry_outlook")
    assert [o[:40] for o in outlook] == ["India's real GDP is expected to grow by ", "The Indian precision optics market is ex",
                                         "India's defence optics segment is projec"]
    joined = " ".join(outlook)
    assert "grew at a CAGR of 9.8%" not in joined  # a past trend, with an "estimated" size: not a forecast
    assert "global optics market" not in joined  # a global forecast
    assert "South Korea and India" not in joined  # names India only at its end


def test_the_industry_report_is_named_with_who_paid_and_who_wrote_it(shape):
    x, _ = shape
    report = x.records["rhp.industry_report"]
    assert report.value == "Assessment of the Indian Precision Optics Market"
    assert report.note == "commissioned and paid for by the issuer; prepared by Sample Research Private Limited"


def test_every_narrative_quote_is_on_its_cited_page_and_holds_the_value(shape):
    x, index = shape
    records = [r for r in x.records.values() if r.field_id in NARRATIVE and r.value is not None]
    assert len(records) == 13
    for r in records:
        assert index.verify_citation(r.citation), r.field_id
        page = squash(index.source.page(r.citation.pdf_page).text)
        assert squash(str(r.value).rstrip(" …")) in page, r.field_id  # the value is the document's own words
    assert {r.citation.printed_page for r in records if r.field_id == "rhp.risk_factors"} == {"1"}
    assert {r.citation.printed_page for r in records if r.field_id == "rhp.strengths"} == {"16"}


def test_without_an_overview_title_the_first_paragraphs_still_open_the_business():
    x, _ = run({"Overview\nWe design": "We design"})
    paragraphs = listed(x, "rhp.business_overview")
    assert len(paragraphs) == 2 and paragraphs[0].startswith("We design and manufacture")


def test_a_long_overview_is_cut_at_a_sentence_end():
    long = " ".join(f"Sentence number {i} describes one more product line that the company makes." for i in range(40))
    x, _ = run({"We supply our products to 140 customers": long + " We supply our products to 140 customers"})
    second = x.records["rhp.business_overview#2"].value
    assert len(second) <= 1200 and second.endswith("makes.")


def test_missing_sections_are_recorded_as_missing_with_the_reason():
    x, _ = run(drop=(18, 19))  # the Industry Overview and Our Business pages
    for field_id in ("rhp.business_overview", "rhp.strengths", "rhp.strategies", "rhp.industry_outlook"):
        record = x.records[field_id]
        assert record.status is FieldStatus.MISSING and record.value is None and record.note, field_id
    assert "rhp.industry_report" not in x.records
    assert len(listed(x, "rhp.risk_factors")) == 3  # the Risk Factors section is still there


# ------------------------------------------------------------------------------------------ by the bold face


def write_rhp_pdf(path: Path) -> Path:
    """The synthetic RHP as a real PDF, headings in Helvetica-Bold. Standard fonts have no rupee sign, so amounts are
    written in Rs."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    _, height = A4
    for page in demo_rhp_pages():
        y = height - 36
        for line in page.rstrip("\n").split("\n"):
            c.setFont("Helvetica-Bold" if line in BOLD_LINES else "Helvetica", 7.5)
            c.drawString(30, y, line.replace("₹", "Rs ").replace("●", "*"))
            y -= 10
        c.showPage()
    c.save()
    return path


@pytest.fixture(scope="module")
def bold_pdf(tmp_path_factory):
    folder = tmp_path_factory.mktemp("bold")
    path = write_rhp_pdf(folder / "rhp.pdf")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    pdf = extract_pdf_text(path, sha256=sha, cache_dir=folder / "cache")
    index = TextIndex.build("RHP-pdf", pdf, drop_boilerplate=False)
    return path, sha, folder / "cache", index


def test_bold_faces_mark_the_headings_including_one_that_ends_with_a_full_stop(bold_pdf):
    path, _, cache, index = bold_pdf
    x = extract_rhp(index, pdf_path=path, cache_dir=cache)
    assert listed(x, "rhp.strengths") == ["In-house design and coating capability across the optical value chain",
                                          "Long-standing relationships with defence and industrial customers",
                                          "A skilled workforce and a quality system certified to international standards."]
    assert len(listed(x, "rhp.strategies")) == 2 and len(listed(x, "rhp.risk_factors")) == 3
    assert len(listed(x, "rhp.business_overview")) == 2 and len(listed(x, "rhp.industry_outlook")) == 3
    strength = x.records["rhp.strengths#3"]
    assert strength.evidence_confidence == 0.95 and strength.note is None
    assert all(index.verify_citation(r.citation) for r in x.records.values()
               if r.field_id in NARRATIVE and r.value is not None)


def test_bold_lines_are_read_once_and_then_come_from_the_cache(bold_pdf, tmp_path):
    path, sha, _, index = bold_pdf
    sections = locate_sections(index.source)
    pages = list(sections.pages("our_business"))
    first = bold_lines(path, pages, sha256=sha, cache_dir=tmp_path)
    assert (tmp_path / f"{sha}.bold.v1.json").is_file()
    keys = first[pages[0]]
    assert line_key("Our Competitive Strengths") in keys and line_key("Particulars Fiscal 2026 Fiscal 2025 Fiscal 2024") in keys
    assert line_key("We plan to appoint distributors in four new countries over the next three years.") not in keys
    again = bold_lines(tmp_path / "gone.pdf", pages, sha256=sha, cache_dir=tmp_path)  # not re-read: the file is gone
    assert again == first
    assert bold_lines(path, [999], sha256=sha, cache_dir=tmp_path) == {999: frozenset()}  # past the last page


def test_a_document_without_bold_fonts_falls_back_to_the_shape(shape):
    x, index = shape
    lines, fonts = section_lines(index, locate_sections(index.source), "our_business", None)
    assert fonts is False and any(ln.bold and ln.text == "Our Competitive Strengths" for ln in lines)


# ------------------------------------------------------------------------------------------ the small parts


def test_sentences_keep_their_offsets_in_the_index(shape):
    _, index = shape
    lines, _ = section_lines(index, locate_sections(index.source), "industry_overview", None)
    spans = [s for b in build_blocks(lines) if b.kind == "para" for s in sentences(b)]
    assert len(spans) >= 6
    for s in spans:
        assert re.sub(r"\s+", " ", index.text[s.start : s.end]).strip() == s.text


def test_clip_cuts_at_a_sentence_end_or_a_word():
    assert clip("Short.", 100) == "Short."
    assert clip("First sentence is here. Second sentence is longer than the limit allows.", 40) == \
        "First sentence is here."
    cut = clip("A very long sentence without any full stop that goes on and on", 30)
    assert cut.endswith(" …") and len(cut) <= 32 and not cut.endswith("  …")


@pytest.mark.parametrize("text, table", [
    ("Share of revenue (%) 84.10 81.30 79.60", True),
    ("Particulars Fiscal 2026 Fiscal 2025 Fiscal 2024", True),
    ("Total 354.00", True),
    ("The company's order book stood at its highest as of March 31, 2025", False),
    ("We supply our products to 140 customers, including defence public sector undertakings", False),
    ("Our revenue from operations grew from ₹2,005.40 million in Fiscal 2024 to ₹2,880.60 million", False),
])
def test_table_rows_are_told_from_prose(text, table):
    assert _tabley(text) is table


def test_a_decimal_is_not_a_sentence_end_and_an_estimate_is_not_a_forecast():
    assert _ENDS.search("Share of revenue 84.10 81.30 79.60") is None
    assert _ENDS.search("as stated in our results of operations.12") is not None
    assert _ENDS.search("and assembly lines.") is not None
    assert _FORWARD.search("to an estimated size of ₹48.0 billion") is None
    assert _FORWARD.search("is estimated to grow at 9%") is not None
    assert _FORWARD.search("the market will reach ₹21 billion") is not None


def test_the_fixture_pages_hold_every_bold_line():
    lines = {ln for page in demo_rhp_pages() for ln in page.split("\n")}
    assert BOLD_LINES <= lines
    assert "Our Competitive Strengths" in OUR_BUSINESS
