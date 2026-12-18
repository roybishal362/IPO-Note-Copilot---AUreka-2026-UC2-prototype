"""The Working workbook: live formulas, inputs on the Sources sheet, text kept as text, and the Excel parity check."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from statistics import median

import pytest
from anchor_fixtures import RULES
from calc_fixtures import CR
from openpyxl import load_workbook
from test_anchor import rich_documents
from test_pipeline import demo_documents, request

from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.calc.xl import excel_template
from ipo_note.config.loader import load_profile
from ipo_note.pipeline import assemble
from ipo_note.records import IST, DocType, ExtractedFieldRecord
from ipo_note.records import BuildClass, ExtractionMethod
from ipo_note.render import xlsx as xlsx_module
from ipo_note.render.parity import ExcelUnavailable, recalculate_and_compare
from ipo_note.render.xlsx import ORDER, build_workbook, workbook_name, write_workbook
from ipo_note.settings import load_settings
from ipo_note.verify.facts import DocumentFields

D = Decimal


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


@pytest.fixture(scope="module")
def run(profile):
    return assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=10 * CR)))


@pytest.fixture(scope="module")
def anchored(profile):
    """A run whose allocation letter lists its investors (nine investors in twelve lines; see anchor_fixtures)."""
    return assemble(rich_documents(), replace(profile, anchor_rules=RULES), request())


def test_sheets_follow_the_brief_and_every_ok_metric_is_somewhere(run):
    wb, formulas = build_workbook(run)
    assert wb.sheetnames == ORDER
    assert len(formulas) > 100
    assert {f.sheet for f in formulas} >= {"Issue & Holding", "Allotment & Bid Economics", "Summary"}
    assert workbook_name(run) == "IPO_Working_Demo_Optics_Limited_2026-10-15.xlsx"


def test_calculated_cells_are_formulas_over_blue_inputs(run):
    wb, formulas = build_workbook(run)
    cell = next(f for f in formulas if f.metric_id == "valuation.market_cap@cap")
    formula = wb[cell.sheet][cell.cell].value
    assert formula.startswith("=") and "Sources!$C$" in formula or "'Issue & Holding'!" in formula
    sources = wb["Sources"]
    inputs = [row for row in sources.iter_rows(min_row=5) if row[2].value is not None]
    assert inputs and all(row[2].font.color.rgb.endswith("0000FF") for row in inputs)  # inputs are blue


def test_a_metric_that_excel_cannot_show_is_a_value_with_its_formula_in_words(run):
    wb, _ = build_workbook(run)
    sheet = wb["Allotment & Bid Economics"]
    row = next(r for r in sheet.iter_rows(min_row=4) if r[8].value == "allotment.threshold.holding")
    assert isinstance(row[1].value, float) and row[1].font.italic  # a search over whole lots: a value, not a formula
    assert row[5].value  # its rule is still written in words


def test_text_is_always_text_whatever_a_document_says(profile):
    hostile = '=HYPERLINK("http://evil.example","click")'
    docs = demo_documents()
    docs.append(DocumentFields("X-1", DocType.RHP, {"rhp.litigation_summary": ExtractedFieldRecord(
        field_id="rhp.litigation_summary", name="x", value=hostile, method=ExtractionMethod.TEXT,
        evidence_confidence=0.9, build_class=BuildClass.PUBLIC)}))
    result = assemble(docs, profile, request())
    wb, _ = build_workbook(result)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and "HYPERLINK" in c.value:
                    assert c.data_type == "s", (ws.title, c.coordinate)


def test_personal_data_in_a_quote_is_masked(run, profile):
    note = "Contact investor@example.org or +91 98765 43210"
    wb, _ = build_workbook(run)
    ws = wb["Summary"]
    from ipo_note.render.xlsx import _text

    _text(ws, "H40", note)
    assert ws["H40"].value == "Contact [email] or [phone]"


def test_a_metric_that_could_not_be_computed_says_why_and_feeds_no_formula(run):
    wb, formulas = build_workbook(run)
    own = {(f.sheet, f.cell) for f in formulas}
    uncomputed = [m for m in run.calc.metrics.values() if m.status.value == "not_computed"]
    assert uncomputed
    found = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows(min_row=4):
            if len(row) > 8 and row[8].value in {m.metric_id for m in uncomputed}:
                assert row[1].value == "not computed" and (ws.title, row[1].coordinate) not in own
                found += 1
    assert found


def test_the_exception_and_policy_sheets_are_filled(run):
    wb, _ = build_workbook(run)
    exc = wb["Exceptions"]
    assert exc["A4"].value.startswith("EXC-") and exc["C4"].value in ("critical", "major", "minor", "info")
    lims = wb["Limits & Policy Tests"]
    flat = " ".join(str(c.value) for row in lims.iter_rows() for c in row if c.value)
    assert "MB-MCAP" in flat and "Strictest condition" in flat


@pytest.mark.skipif(sys.platform != "win32", reason="Excel parity needs Excel through COM")
def test_excel_recalculates_every_formula_to_the_engines_value(run, tmp_path):
    wb, formulas = build_workbook(run)
    path = tmp_path / "working.xlsx"
    wb.save(path)
    try:
        report = recalculate_and_compare(path, formulas)
    except ExcelUnavailable:
        pytest.skip("Excel is not available")
    assert report.ok, report.describe()
    assert report.checked == len(formulas) and report.saved
    cached = load_workbook(path, data_only=True)
    first = formulas[0]
    assert cached[first.sheet][first.cell].value == pytest.approx(float(first.expected), rel=1e-9)  # values cached


def test_a_changed_input_moves_the_working_in_excel(run, tmp_path):
    if sys.platform != "win32":
        pytest.skip("needs Excel")
    wb, formulas = build_workbook(run)
    sources = wb["Sources"]
    row = next(r for r in sources.iter_rows(min_row=5) if r[0].value and "price_band_high" in str(r[0].value))
    cap_before = row[2].value
    row[2].value = cap_before + 10
    path = tmp_path / "moved.xlsx"
    wb.save(path)
    try:
        report = recalculate_and_compare(path, formulas, save=False)
    except ExcelUnavailable:
        pytest.skip("Excel is not available")
    moved = {cell.metric_id for cell, _ in report.mismatches}
    assert "valuation.market_cap@cap" in moved  # the working follows the input; the stale engine value no longer matches


def test_the_translator_refuses_what_it_cannot_translate_faithfully():
    assert excel_template(lambda a, b: a * b, 2) == "{0}*{1}"
    assert excel_template(lambda a, b: a * b, 3) is None  # input count mismatch
    assert excel_template(lambda a: len(str(a)), 1) is None
    assert excel_template(lambda *v: sum(v) / len(v), 3) == "SUM({0},{1},{2})/3"
    assert excel_template(lambda a, b: a if a > b else b, 2) == "IF({0}>{1},{0},{1})"
    assert datetime(2026, 1, 1, tzinfo=IST)


# ------------------------------------------------------------------------------------------ the anchor book


def test_one_live_row_per_anchor_investor_with_the_unclassified_ones_marked(anchored):
    wb, formulas = build_workbook(anchored)
    ws = wb["Anchor Investors"]
    assert [ws[f"B{r}"].value for r in range(4, 7)] == ["ALPHA MUTUAL FUND", "BETA TRUSTEE LTD",
                                                       "DELTA ASIA OPPORTUNITIES PTE LTD"]
    assert [ws[f"C{r}"].value for r in (4, 6)] == ["Mutual funds", "Foreign portfolio investors"]
    assert ws["F4"].value == 2 and ws["F13"].value == 12  # lines of the first investor, lines of the whole book
    assert str(ws["G4"].value).startswith("=SUM(Sources!$C$")  # shares: a sum of input cells, not a typed number
    assert ws["H4"].value == "=($G$4/'Anchor Analysis'!$B$5)*100"  # share of the book: over the book's total
    assert str(ws["I4"].value).startswith("=SUM(Sources!$C$") and ws["J4"].value == "=I4/10000000"
    eta = next(r for r in range(4, 13) if ws[f"B{r}"].value == "ETA GROWTH FUND")
    assert ws[f"D{eta}"].value == "Not classified" and ws[f"D{eta}"].fill.fgColor.rgb.endswith("FBE7C2")
    assert not ws["D4"].fill.fgColor.rgb.endswith("FBE7C2")
    registered = {f.cell for f in formulas if f.sheet == "Anchor Investors"}
    assert {f"{col}{row}" for col in "GHI" for row in range(4, 13)} <= registered  # every figure is parity-checked


def test_the_total_row_links_to_the_book_totals(anchored):
    wb, formulas = build_workbook(anchored)
    ws = wb["Anchor Investors"]
    assert ws["B13"].value == "All investors"
    assert ws["G13"].value == "='Anchor Analysis'!$B$5" and ws["I13"].value == "='Anchor Analysis'!$B$7"
    assert ("Anchor Investors", "G13", "anchor.book.shares_listed") in {(f.sheet, f.cell, f.metric_id) for f in formulas}


def test_the_analysis_sheet_has_the_metrics_first_and_the_letters_own_figures_below(anchored):
    wb, _ = build_workbook(anchored)
    ws = wb["Anchor Analysis"]
    labels = {ws[f"A{r}"].value: r for r in range(1, ws.max_row + 1) if ws[f"A{r}"].value}
    assert {"Distinct anchor investors", "Top 5 concentration", "Share of the anchor book: mutual funds"} <= set(labels)
    heading = labels["As read from the allocation letter and the exchange's post-anchor parameters"]
    assert heading > max(labels["Distinct anchor investors"], labels["Top 10 concentration"])
    below = [ws[f"A{r}"].value for r in range(heading + 2, ws.max_row + 1)]
    assert any("anchor" in str(v).lower() for v in below)
    assert not any(str(v).startswith("Shares allocated to ALPHA") for v in below)  # the lines are on Sources, not here


def test_a_letter_without_its_lines_says_so_instead_of_an_empty_table(run):
    wb, _ = build_workbook(run)
    assert wb["Anchor Investors"]["A4"].value.startswith("The allocation letter's lines were not read")
    assert wb["Anchor Analysis"]["A4"].value is None or "Anchor" not in str(wb["Anchor Analysis"]["B5"].value)


def test_every_line_of_the_letter_is_an_input_with_its_page(anchored):
    wb, _ = build_workbook(anchored)
    sources = wb["Sources"]
    rows = [r for r in sources.iter_rows(min_row=5, values_only=True) if r[0] and "anchor.allocation_rows.shares" in str(r[0])]
    assert len(rows) == 12 and all(isinstance(r[2], float) for r in rows)
    assert {r[4] for r in rows} == {"document"}  # read from the letter, not assumed


def test_a_formula_too_long_for_a_cell_is_written_as_its_value(anchored, monkeypatch):
    monkeypatch.setattr(xlsx_module, "_MAX_FORMULA", 40)
    wb, formulas = build_workbook(anchored)
    cell = wb["Anchor Analysis"]["B5"]  # the sum of all twelve lines
    assert isinstance(cell.value, float) and cell.value == 1_000_000 and cell.font.italic
    assert ("Anchor Analysis", "B5") not in {(f.sheet, f.cell) for f in formulas}
    assert any(f.sheet == "Anchor Analysis" for f in formulas)  # the short ones are still formulas


@pytest.mark.skipif(sys.platform != "win32", reason="Excel parity needs Excel through COM")
def test_excel_recalculates_the_anchor_formulas_to_the_engines_values(anchored, tmp_path):
    wb, formulas = build_workbook(anchored)
    path = tmp_path / "anchored.xlsx"
    wb.save(path)
    try:
        report = recalculate_and_compare(path, formulas)
    except ExcelUnavailable:
        pytest.skip("Excel is not available")
    assert report.ok, report.describe()
    assert sum(1 for f in formulas if f.sheet == "Anchor Investors") == 9 * 3 + 2
    cached = load_workbook(path, data_only=True)["Anchor Investors"]
    assert cached["G4"].value == 250_000 and cached["H4"].value == pytest.approx(25.0)
    assert cached["I4"].value == 50_000_000 and cached["J4"].value == pytest.approx(5.0)


def test_a_long_list_is_nested_so_that_excel_accepts_it():
    args = [f"{{{i}}}" for i in range(450)]
    nested = excel_template(lambda *v: sum(v), 450)
    assert nested == "SUM(" + ",".join("SUM(" + ",".join(args[a:b]) + ")" for a, b in ((0, 200), (200, 400), (400, 450))) + ")"
    assert excel_template(lambda *v: max(v), 250).startswith("MAX(MAX({0},")
    assert excel_template(lambda *v: min(v), 250).startswith("MIN(MIN({0},")
    assert excel_template(lambda *v: sum(v), 200) == "SUM(" + ",".join(args[:200]) + ")"  # at the limit: not nested


def test_what_does_not_nest_or_has_nothing_to_add_is_left_as_a_value():
    assert excel_template(lambda *v: median(v), 250) is None  # a median of medians is not the median
    assert excel_template(lambda *v: median(v), 5) == "MEDIAN({0},{1},{2},{3},{4})"
    assert excel_template(lambda *v: sum(v), 0) is None  # SUM() with no argument is not a formula Excel opens
