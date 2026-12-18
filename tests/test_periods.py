from datetime import date

from ipo_note.extract.periods import Period, Row, clean_label, find_row, header_end, match_tier, parse_period_header, parse_rows


def labels(periods):
    return [p.label for p in periods]


def test_period_header_dates_with_several_years():
    periods = parse_period_header("Particulars As at June 30, 2026 As at March 31, 2026 2025 2024")
    assert labels(periods) == ["3M to 2026-06-30", "FY2026", "FY2025", "FY2024"]
    assert periods[0].kind == "stub" and periods[0].months == 3


def test_period_header_years_on_the_next_line():
    """Each heading takes one year from the row below and the last heading takes the rest."""
    assert labels(parse_period_header("As at September 30, As at March 31,\n2026 2026 2025 2024")) == [
        "6M to 2026-09-30", "FY2026", "FY2025", "FY2024"]
    assert labels(parse_period_header("As at March 31,\n2026 2025 2024")) == ["FY2026", "FY2025", "FY2024"]
    assert labels(parse_period_header("Fiscal\n2026 2025 2024")) == ["FY2026", "FY2025", "FY2024"]
    assert labels(parse_period_header("For the period ended\nJune 30, 2026#\nFor the period ended\nMarch 31, 2026#")) == [
        "3M to 2026-06-30", "FY2026"]


def test_period_header_fiscal_words():
    assert labels(parse_period_header("Six months ended September 30, 2026 Fiscal 2026 Fiscal 2025")) == ["6M to 2026-09-30", "FY2026", "FY2025"]
    assert labels(parse_period_header("FY 2025-26 FY 2024-25")) == ["FY2026", "FY2025"]
    assert labels(parse_period_header("FY26 FY25 FY24")) == ["FY2026", "FY2025", "FY2024"]
    assert labels(parse_period_header("Financial Year 2026")) == ["FY2026"]
    assert labels(parse_period_header("FY 2024-26")) == []  # not a fiscal year


def test_stub_period_months_follow_the_indian_fiscal_year():
    assert Period(end=date(2025, 12, 31), kind="stub", months=9).label == "9M to 2025-12-31"
    assert labels(parse_period_header("Nine months ended December 31, 2025")) == ["9M to 2025-12-31"]


def test_header_end_skips_dates_years_and_day_numbers():
    text = "Summary Statement\n(₹ in million)\nAs at June 30, As at March 31,\n2026 2026 2025\nTotal Equity 10.00 20.00 30.00\n"
    assert text[header_end(text):].startswith("Total Equity")
    kpi = "Sr. No. KPI Units Q1 FY26 FY25\n1 EBITDA(1) ₹ million 1.00 2.00\n"
    assert kpi[header_end(kpi):].startswith("1 EBITDA")


def test_rows_with_wrapped_labels_and_footnotes():
    text = (
        "Equity\n"
        "Equity Share Capital 180.00 180.00\n"
        "Restated Profit for the\n"
        "period/year 139.70 330.15\n"
        "Total equity attributable to\n"
        "owners\n"
        "2,450.10 2,310.40\n"
        "5 EBITDA(5) ₹ million (130.37) 1,046.18\n"
        "6 EBITDA Margin(6) % (36.21%) 28.85\n"
        "2 Revenue Growth(2) % NA 19.52\n"
        "Other Income 3 19.80 35.20\n"
    )
    rows = {r.label: r.cells for r in parse_rows(text, 2)}
    assert rows["Equity Share Capital"] == ("180.00", "180.00")  # the heading "Equity" is not joined to it
    assert rows["Restated Profit for the period/year"] == ("139.70", "330.15")
    assert rows["Total equity attributable to owners"] == ("2,450.10", "2,310.40")
    assert rows["EBITDA ₹ million"] == ("(130.37)", "1,046.18")
    assert rows["EBITDA Margin %"] == ("(36.21%)", "28.85")
    assert rows["Revenue Growth %"] == ("NA", "19.52")
    assert rows["Other Income"] == ("19.80", "35.20")  # the note number column is not data


def test_find_row_prefers_the_exact_metric():
    rows = [Row("EBITDA Margin %", ("1",), 0, 1), Row("EBITDA ₹ million", ("2",), 2, 3), Row("Revenues from operations", ("3",), 4, 5)]
    assert find_row(rows, ("EBITDA",)).cells == ("2",)
    assert find_row(rows, ("EBITDA Margin",)).cells == ("1",)
    assert find_row(rows, ("Revenue",)) is None  # no mid-word match
    assert match_tier("restated profit for the year, net of tax", "restated profit for the year") == 1
    assert match_tier("total equity attributable to owners", "total equity") == 2


def test_clean_label():
    assert clean_label("5 EBITDA(5) ₹ million") == "EBITDA ₹ million"
    assert clean_label("(a) Revenue from Operations#") == "Revenue from Operations"
    assert clean_label("ROCE %(9) %") == "ROCE % %"
