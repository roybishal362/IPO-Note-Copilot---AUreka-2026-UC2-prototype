"""The investment-committee note: labelled lines, honest gaps, nothing invented, and a PDF made by Word."""

from __future__ import annotations

import re
import sys
from dataclasses import replace
from decimal import Decimal

import pytest
from anchor_fixtures import BOOK, RULES, letter_pages
from calc_fixtures import CR
from docx import Document
from test_anchor import rich_documents
from test_pipeline import demo_documents, request

from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.pipeline import assemble
from ipo_note.records import BuildClass, ExtractedFieldRecord, ExtractionMethod
from ipo_note.render.note import build_note, crore, house, in_crore, indian, note_name, percent, write_note
from ipo_note.settings import load_settings
from ipo_note.verify.facts import DocumentFields


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


@pytest.fixture(scope="module")
def run(profile):
    return assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))


def _text(doc) -> str:
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


STUB = "6M to 2026-09-30"
# A company that trips every reviewer point (Rs crore): operating cash out in a profitable FY2026, inventories up 2.3
# times, receivable days from 49 to 88, contingent liabilities 15% of net worth, borrowings 1.2 times net worth.
STRESSED = {
    "rhp.revenue": {"FY2024": 150, "FY2025": 200, "FY2026": 250, STUB: 140},
    "rhp.pat": {"FY2024": 20, "FY2025": 30, "FY2026": 40, STUB: 22},
    "rhp.net_worth": {"FY2024": 110, "FY2025": 140, "FY2026": 180, STUB: 200},
    "rhp.ebitda": {"FY2026": 60}, "rhp.finance_costs": {"FY2026": 12},
    "rhp.borrowings_long_term": {"FY2026": 120, STUB: 150}, "rhp.borrowings_short_term": {"FY2026": 60, STUB: 90},
    "rhp.cash_and_bank": {"FY2026": 20, STUB: 15}, "rhp.other_bank_balances": {"FY2026": 5, STUB: 5},
    "rhp.cfo": {"FY2024": 10, "FY2025": 12, "FY2026": -15},
    "rhp.inventories": {"FY2024": 30, "FY2025": 40, "FY2026": 55, STUB: 70},
    "rhp.trade_receivables": {"FY2024": 20, "FY2025": 35, "FY2026": 60},
    "rhp.contingent_liabilities": {STUB: 30},
}


def with_statements(statements: dict[str, dict[str, int]]):
    records = {f"{field}@{period}": ExtractedFieldRecord(
        field_id=field, name=field, value=Decimal(amount) * CR, unit="rupee", period=period,
        method=ExtractionMethod.TABLE, evidence_confidence=0.95, build_class=BuildClass.PUBLIC)
        for field, series in statements.items() for period, amount in series.items()}
    docs = [DocumentFields(d.doc_id, d.doc_type, {**d.records, **records}) if d.doc_id == "RHP-1" else d
            for d in demo_documents()]
    profile = load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))
    return assemble(docs, profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))


@pytest.fixture(scope="module")
def stressed():
    return with_statements(STRESSED)


def test_indian_grouping_and_rounding():
    assert indian(Decimal("123456789.5")) == "12,34,56,789.50"
    assert indian(Decimal("-1234.567"), 1) == "-1,234.6"
    assert indian(Decimal("999.995")) == "1,000.00"
    assert indian(Decimal(0), 0) == "0"
    assert crore(None) == "not available" and percent(None) == "not available"
    assert crore(Decimal(10) ** 9) == "Rs 100.00 crore"


def test_engine_text_takes_the_notes_rupee_style_and_quotations_keep_theirs():
    assert house("at least \u20b91,500.00 crore") == "at least Rs 1,500.00 crore"
    assert house("\u20b9 5 and \u20b9-12.04 crore") == "Rs 5 and Rs -12.04 crore"
    assert house("the \u20b9 sign alone") == "the \u20b9 sign alone"  # no amount follows: left as written


def test_one_note_writes_amounts_one_way_outside_quotations(run):
    text = _text(build_note(run))
    outside = re.sub(r"\u201c[^\u201d]*\u201d", "", text)  # the issuer's quoted words keep their own notation
    assert "\u20b9" not in outside, [line for line in outside.splitlines() if "\u20b9" in line][:3]
    assert "Rs " in outside


def test_the_objects_of_the_offer_are_the_issuers_words_in_quotation_marks(profile):
    stated = "to fund a new coating line of \u20b942.00 crore and for general corporate purposes"
    record = ExtractedFieldRecord(field_id="rhp.objects", name="Objects of the offer", value=stated,
                                  method=ExtractionMethod.TEXT, evidence_confidence=0.9, build_class=BuildClass.PUBLIC)
    docs = [DocumentFields(d.doc_id, d.doc_type, {**d.records, "rhp.objects": record}) if d.doc_id == "RHP-1" else d
            for d in demo_documents()]
    stating = assemble(docs, profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))
    summary = next(t for t in build_note(stating).tables if t.rows[0].cells[0].text == "Item")
    objects = next(r for r in summary.rows if r.cells[0].text == "Objects of the offer").cells[2].text
    assert objects.startswith(f"\u201c{stated}\u201d"), objects  # as written: no capital added, the rupee sign kept


def test_a_conditional_rule_states_its_condition_as_a_sentence_of_its_own(profile):
    big = assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=100 * CR)))
    policy = next(t for t in build_note(big).tables if t.rows[0].cells[0].text == "Test")
    detail = next(r for r in policy.rows if r.cells[0].text == "MB-HOLDING").cells[4].text
    assert "were allotted. Condition: QIB subscription of at least" in detail, detail


def test_the_note_has_every_section_and_says_what_it_is(run):
    text = _text(build_note(run))
    for heading in ("1. EXECUTIVE SUMMARY".title(), "Policy and regulatory tests", "Open findings for the reviewer",
                    "Recommendation and sign-off", "sources and labels"):
        assert heading.lower() in text.lower()
    assert "Investment Committee" in text and "Treasury Front Office" in text
    assert "does not recommend an investment" in text


def test_the_business_summary_is_the_issuers_own_words_with_a_source(run):
    doc = build_note(run)
    summary = doc.tables[2]  # header block, status banner, then the executive summary
    business = next(row for row in summary.rows if row.cells[0].text == "Business")
    assert business.cells[1].text == "F"
    assert re.fullmatch(r"“Demo Optics designs and manufactures precision optical lenses and coatings for defence and "
                        r"industrial customers\. Its products are made at one facility in Pune\.” \[\d+\]",
                        business.cells[2].text)
    assert "No language model has written any text in this note" in _text(doc)


def test_a_missing_overview_is_said_in_place_not_drafted(profile):
    docs = [DocumentFields(d.doc_id, d.doc_type, {k: v for k, v in d.records.items()
                                                  if not k.startswith("rhp.business_overview")})
            for d in demo_documents()]
    result = assemble(docs, profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))
    text = _text(build_note(result))
    assert "Not found in the offer document's business section" in text
    assert any(e.subject == "rhp.business_overview" and e.severity == "major" for e in result.exceptions)


def test_every_label_is_one_of_the_four(run):
    doc = build_note(run)
    summary = doc.tables[2]
    labels = {row.cells[1].text for row in summary.rows[1:]}
    assert labels <= {"F", "C", "R", "AI"} and {"F", "C"} <= labels


def test_the_sections_follow_the_banks_order_and_number_themselves(run):
    headings = [p.text for p in build_note(run).paragraphs if re.match(r"^\d+\. [^a-z]+$", p.text)]  # set in capitals
    titles = [h.split(". ", 1)[1] for h in headings]
    assert [int(h.split(".")[0]) for h in headings] == list(range(1, len(headings) + 1))
    order = ["EXECUTIVE SUMMARY", "THE COMPANY, IN THE OFFER DOCUMENT'S WORDS",
             "INDUSTRY OUTLOOK (ADDED TO THE BANK'S NOTE LAYOUT)", "ISSUE STRUCTURE AT THE CAP OF THE PRICE BAND",
             "FINANCIAL SUMMARY (RESTATED, CONSOLIDATED)", "VALUATION AND LISTED PEERS", "ANCHOR BOOK",
             "KEY RISKS, AS THE ISSUER RANKS THEM (ADDED TO THE BANK'S NOTE LAYOUT)",
             "PROPOSED APPLICATION AND EXPECTED ALLOTMENT", "POLICY AND REGULATORY TESTS",
             "OPEN FINDINGS FOR THE REVIEWER", "POINTS FOR THE COMMITTEE", "RECOMMENDATION AND SIGN-OFF"]
    assert titles == order


def test_the_narrative_is_quoted_with_sources_and_the_paid_report_is_flagged(run):
    doc = build_note(run)
    text = _text(doc)
    assert re.search(r"- In-house design and coating capability across the optical value chain \[\d+\]", text)
    assert re.search(r"- Expand coating capacity at the Pune facility \[\d+\]", text)
    assert re.search(r"1\. We depend on a few customers for a large share of our revenue\. \[\d+\]", text)
    assert re.search(r"- “The Indian precision optics market is expected to grow at a CAGR of 11\.5% between Fiscal 2026 "
                     r"and Fiscal 2031\.” \[\d+\]", text)
    assert "commissioned and paid for by the issuer" in text
    assert "The issuer paid for this report, so its forecasts are not an independent view." in text
    assert "Promoters: Ravi Menon [" in text


def test_the_points_for_the_committee_state_figures_and_never_recommend(run):
    doc = build_note(run)
    paras = [p.text for p in doc.paragraphs]
    at = paras.index(next(p for p in paras if p.endswith("POINTS FOR THE COMMITTEE")))
    end = paras.index(next(p for p in paras if p.endswith("RECOMMENDATION AND SIGN-OFF")))
    points = [p for p in paras[at + 1 : end] if p.startswith("- ")]
    assert points and all(re.search(r"\((?:F|C|R)\)$", p) for p in points)
    assert any(p.startswith("- Policy tests: ") for p in points)
    assert any(p.startswith("- Findings: ") for p in points)
    assert not any(re.search(r"\brecommend(?:s|ed)?\b(?! an investment)", p, re.IGNORECASE) for p in points)


def test_the_audit_trail_head_is_printed_for_a_later_check(run):
    from ipo_note.render.note import AuditStamp

    head = "ab" * 32
    signed = _text(build_note(run, trail=AuditStamp(41, head, True)))
    assert f"entry 41, hash {head}" in signed and f"ipo-note audit verify --expect 41:{head}" in signed
    broken = _text(build_note(run, trail=AuditStamp(41, head, False, "entry 7 was changed")))
    assert "Audit trail check FAILED when this version was written: entry 7 was changed. Do not sign this copy." in broken
    assert "Audit trail: none attached" in _text(build_note(run))


def test_facts_carry_a_source_marker_and_the_annex_lists_it(run):
    doc = build_note(run)
    text = _text(doc)
    assert "Demo Optics Limited [1]" in text
    annex = doc.tables[-1]
    assert annex.rows[1].cells[0].text == "1" and annex.rows[1].cells[2].text  # document and page


def test_a_missing_fact_is_shown_as_missing_not_as_zero(run):
    text = _text(build_note(run))
    assert "not available" in text and not re.search(r"(?<![\d,])0 equity shares", text)


def test_the_policy_headline_starts_with_a_capital():
    from ipo_note.render.note import _Note  # noqa: F401  (the class is part of the module's surface)

    profile = load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))
    result = assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))
    headline = result.compliance.summary.headline
    for sentence in headline.split(". "):
        assert sentence[:1] == sentence[:1].upper(), sentence


def test_personal_data_in_a_fact_is_masked_in_the_note(run):
    from ipo_note.render.word import runs

    doc = Document()
    runs(doc.add_paragraph(), "write to investor@example.org or +91 98765 43210")
    assert doc.paragraphs[0].text == "write to [email] or [phone]"


def test_the_file_name_is_safe(run):
    assert note_name(run) == "IC_Note_Demo_Optics_Limited_2026-10-15"


def test_without_word_the_docx_is_still_written(run, tmp_path):
    out = write_note(run, tmp_path, pdf=False)
    assert out.docx.is_file() and out.pdf is None
    assert Document(out.docx).tables


@pytest.mark.skipif(sys.platform != "win32", reason="the PDF is exported by Word through COM")
def test_word_exports_a_pdf_with_the_pages_it_counted(run, tmp_path):
    out = write_note(run, tmp_path)
    if out.pdf is None:
        pytest.skip(out.note)
    assert out.pdf.is_file() and out.pdf.stat().st_size > 5_000
    assert out.pages and out.pages >= 2
    import pypdfium2 as pdfium

    assert len(pdfium.PdfDocument(out.pdf)) == out.pages


# --------------------------------------------------------------------------- leverage, cash and the points


def test_the_leverage_table_groups_debt_cash_and_working_capital(stressed):
    doc = build_note(stressed)
    table = next(t for t in doc.tables if any(r.cells[0].text == "Total borrowings (C)" for r in t.rows))
    rows = {r.cells[0].text: [c.text for c in r.cells[1:]] for r in table.rows}
    assert list(rows)[1:] == ["Total borrowings (C)", "Net debt (C)", "Debt to equity (C)",
                              "Interest coverage, EBITDA / finance costs (C)", "Net cash from operating activities (F)",
                              "Operating cash flow to PAT (C)", "Inventory, days of revenue (C)",
                              "Receivables, days of revenue (C)"]
    assert rows["Rs crore unless stated"] == ["FY2024", "FY2025", "FY2026", STUB]
    assert rows["Total borrowings (C)"] == ["-", "-", "180.00", "240.00"]  # bare figures under the Rs crore header
    assert rows["Net debt (C)"][3] == "220.00" and rows["Debt to equity (C)"][3] == "1.20x"
    assert rows["Net cash from operating activities (F)"] == ["10.00", "12.00", "-15.00", "-"]
    assert rows["Receivables, days of revenue (C)"] == ["49", "64", "88", "-"]


def test_reviewer_points_state_the_figures_they_rest_on(stressed):
    text = _text(build_note(stressed))
    assert ("Operating cash flow was negative in FY2026 (Rs -15.00 crore) although the company reported a profit "
            "in that year (Rs 40.00 crore).") in text
    assert "Inventories rose from Rs 30.00 crore (FY2024) to Rs 70.00 crore (30 September 2026), 2.3 times." in text
    assert "Receivables went from 49 days of revenue (FY2024) to 88 days (FY2026)." in text
    assert ("Contingent liabilities not provided for are Rs 30.00 crore, 15.00% of net worth (at 30 September "
            "2026).") in text
    assert "Borrowings exceed net worth: debt to equity 1.20x (30 September 2026)." in text


def test_a_steady_company_gets_the_table_but_no_points():
    steady = {field: dict(series) for field, series in STRESSED.items()}
    steady["rhp.cfo"] = {"FY2024": 10, "FY2025": 12, "FY2026": 30}
    steady["rhp.inventories"] = {"FY2024": 30, "FY2025": 32, "FY2026": 35, STUB: 36}
    steady["rhp.trade_receivables"] = {"FY2024": 20, "FY2025": 26, "FY2026": 30}
    steady["rhp.contingent_liabilities"] = {STUB: 5}
    steady["rhp.borrowings_long_term"] = {"FY2026": 40, STUB: 40}
    text = _text(build_note(with_statements(steady)))
    assert "Leverage, cash generation and working capital" in text
    assert "Points for the reviewer" not in text


def test_without_statements_there_is_no_leverage_table(run):
    text = _text(build_note(run))
    assert "Leverage, cash generation" not in text and "Points for the reviewer" not in text
    assert in_crore(None) == "-" and in_crore(Decimal(10) ** 9) == "100.00"


# ------------------------------------------------------------------------------------------ the anchor book


def anchored_run(*, decided=(), pages=None):
    profile = replace(load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"})), anchor_rules=RULES)
    return assemble(rich_documents(pages), profile,
                    request(reviewer=ReviewerInputs(application_amount=10 * CR, anchor_origin=decided)))


@pytest.fixture(scope="module")
def anchored():
    return anchored_run()


def _anchor_table(doc) -> list[list[str]]:
    """The rows of the table of largest investors."""
    table = next(t for t in doc.tables if t.rows[0].cells[0].text.startswith("Largest anchor investors"))
    return [[c.text for c in row.cells] for row in table.rows]


def test_the_anchor_section_says_who_the_anchors_are_and_how_concentrated_the_book_is(anchored):
    text = _text(build_note(anchored))
    assert "9 investors through 12 allocation lines" in text
    assert "2 fund houses through 4 schemes" in text and "1 insurer through 2 schemes or accounts" in text
    assert "The 5 largest investors hold 72.00% of the book" in text
    assert "10 largest" not in text  # the book has only nine investors, so a top ten says nothing more
    assert "Domestic institutions 64.00%; foreign investors 28.00%; not classified 8.00%" in text


def test_the_largest_investors_are_listed_with_their_category_origin_and_share(anchored):
    rows = _anchor_table(build_note(anchored))
    assert rows[0] == ["Largest anchor investors (C)", "Category", "Origin", "Shares", "Share"]
    assert rows[1] == ["ALPHA MUTUAL FUND", "Mutual funds", "Domestic institutions", "2,50,000", "25.00%"]
    assert rows[3] == ["DELTA ASIA OPPORTUNITIES PTE LTD", "Foreign portfolio investors", "Foreign investors", "1,20,000",
                       "12.00%"]
    assert len(rows) == 10  # the header and the nine investors
    assert [r[3] for r in rows[1:]] == sorted((r[3] for r in rows[1:]), key=lambda v: -int(v.replace(",", "")))


def test_an_investor_nothing_proves_is_named_and_left_to_the_reviewer(anchored):
    text = _text(build_note(anchored))
    assert ("Origin not classified: ETA GROWTH FUND. Nothing in its name shows whether it is domestic or foreign, so its "
            "share is shown apart from both until a reviewer decides.") in text


def test_several_unclassified_investors_are_named_together():
    pages = [p.replace("IOTA VENTURES LLC", "IOTA VENTURES") for p in letter_pages()]
    text = _text(build_note(anchored_run(pages=pages)))
    # named in the book's order, the larger holding first
    assert "Origin not classified: IOTA VENTURES and ETA GROWTH FUND. Nothing in their names shows whether they are" in text
    assert "so their shares are shown apart from both" in text


def test_a_reviewers_decision_is_shown_as_one_and_closes_the_note():
    doc = build_note(anchored_run(decided=(("other:ETA GROWTH FUND", "foreign"),)))
    text = _text(doc)
    assert "Origin not classified" not in text and "not classified" not in text
    eta = next(r for r in _anchor_table(doc) if r[0] == "ETA GROWTH FUND")
    assert eta[2] == "Foreign investors (R)"  # R: entered by a reviewer
    assert "Domestic institutions 64.00%; foreign investors 36.00%" in text


def test_a_long_book_lists_ten_and_points_to_the_workbook_for_the_rest():
    book = [(i, f"INVESTOR {chr(64 + i)} FUND", 100 - i, "other") for i in range(1, 13)]
    text = _text(build_note(anchored_run(pages=letter_pages(book))))
    assert "12 investors through 12 allocation lines" in text
    assert "The 5 largest investors hold" in text and "the 10 largest hold" in text
    assert "2 further investors are listed on the Anchor Investors sheet of the Working workbook." in text


def test_a_letter_without_its_lines_still_shows_what_the_letter_states(run):
    text = _text(build_note(run))
    assert "7. ANCHOR BOOK" in "\n".join(p.text for p in build_note(run).paragraphs)
    assert "Anchor allocation price (F)" in text
    assert "Anchor investors (C)" not in text and "Largest anchor investors" not in text


def test_the_book_used_for_these_tests_is_the_one_the_letter_pages_describe():
    assert len(BOOK) == 12 and sum(shares for _, _, shares, _ in BOOK) == 1_000_000
