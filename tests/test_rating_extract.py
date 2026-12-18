"""Rating rationale extraction on synthetic rationales in two agencies' layouts (no real rating text)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from helpers import pdftext

from ipo_note.extract.base import TextIndex
from ipo_note.extract.rating import _kfi_periods, extract_rating_rationale
from ipo_note.records import BuildClass, FieldStatus

CRISIL_STYLE = """Rating Rationale
March 3, 2026 | Mumbai
Demo Optics Limited
'Crisil A-/Stable/Crisil A2+' reaffirmed on Bank Debt
Rating Action
Total Bank Loan Facilities Rated Rs.250 Crore
Regulator Of
Instrument
Long Term Rating Crisil A-/Stable (Reaffirmed) RBI
Short Term Rating Crisil A2+ (Reaffirmed) RBI
1 crore = 10 million
Detailed Rationale
Crisil Ratings has reaffirmed its ratings on the bank facilities of Demo Optics Limited.
Its contract manufacturer Demo Circuits Limited (rated Crisil AA-/Stable) supplies the boards.
"""

CARE_STYLE = """Press Release
Demo Optics Limited
September 20, 2026
Ratings
Facilities/Instruments Amount (Rs crore) Rating Rating Action
Long Term Bank Facilities 180.00 CARE BBB+; Stable Assigned
Short Term Bank Facilities 20.00 CARE A2 Assigned
Rationale and key rating drivers
The ratings draw comfort from the promoters' experience. Its parent's long-term rating is CARE AA; Stable.
"""


def extract(text: str):
    index = TextIndex.build("RATING-demo", pdftext(text), drop_boilerplate=False)
    return extract_rating_rationale(index, build_class=BuildClass.LICENSED)


def test_crisil_layout_reads_the_summary_not_the_body():
    res = extract(CRISIL_STYLE)
    rec = res.records
    assert rec["rating.long_term_bank_facilities#CRISIL"].value == "Crisil A-/Stable (Reaffirmed)"
    assert rec["rating.short_term_bank_facilities#CRISIL"].value == "Crisil A2+ (Reaffirmed)"
    assert rec["rating.date#CRISIL"].value == date(2026, 3, 3)
    assert rec["rating.company#CRISIL"].value == "Demo Optics Limited"
    assert rec["rating.facilities_amount"].value == Decimal(250) * 10**7
    # the supplier's rating in the analysis is never taken for the issuer's
    assert all("AA-" not in str(r.value) for r in rec.values())
    assert all(r.build_class is BuildClass.LICENSED for r in rec.values())
    assert rec["rating.long_term_bank_facilities#CRISIL"].citation.pdf_page == 1
    assert res.problems == []


def test_care_layout_table_rows():
    rec = extract(CARE_STYLE).records
    assert rec["rating.long_term_bank_facilities#CARE"].value == "CARE BBB+; Stable Assigned"
    assert rec["rating.short_term_bank_facilities#CARE"].value == "CARE A2 Assigned"
    assert rec["rating.date#CARE"].value == date(2026, 9, 20)
    assert all("AA;" not in str(r.value) for r in rec.values())  # a long-term rating in the analysis is not taken


def test_title_line_is_used_when_there_is_no_rating_table():
    text = CRISIL_STYLE.replace("Long Term Rating Crisil A-/Stable (Reaffirmed) RBI\n", "")
    rec = extract(text).records
    assert rec["rating.long_term_bank_facilities#CRISIL"].value.startswith("Crisil A-/Stable")
    assert rec["rating.long_term_bank_facilities#CRISIL"].evidence_confidence < 0.9


def test_outlook_section_that_disagrees_is_a_problem():
    res = extract(CRISIL_STYLE + "Outlook Negative\nCrisil Ratings believes ...\n")
    assert any("Outlook section says negative" in p for p in res.problems)


def test_no_rating_is_missing_not_invented():
    res = extract("Rating Rationale\nMarch 3, 2026\nDemo Optics Limited\nDetailed Rationale\nNo ratings here.\n")
    assert res.records["rating.long_term_bank_facilities"].status is FieldStatus.MISSING


# ------------------------------------------------------------------------------- key financial indicators

CR = Decimal(10) ** 7

# The agency's own table, newest year first, the unit in each row, gearing on its adjusted basis.
CRISIL_KFI = """Key Financial Indicators
As on / for the period ended March 31 Unit 2026 2025
Operating income Rs.Crore 250.40 210.10
Reported profit after tax Rs.Crore 30.20 24.80
PAT margins % 12.06 11.80
Adjusted debt/adjusted networth Times 0.45 0.52
Interest coverage Times 6.10 5.40
"""

# Oldest year first, the dates on the heading's own line, a quarter column and a cell that is not meaningful.
CARE_KFI = """Brief Financials (₹ crore) 31-03-2025 (A) 31-03-2026 (A) Q1FY27 (UA)
Total operating income 180.25 220.60 60.10
PBILDT 30.10 38.40 9.20
PAT 15.05 19.90 4.10
Overall gearing (times) 0.80 0.70 0.65
Interest coverage (times) 4.20 NM 5.00
A: Audited; UA: Unaudited; NM: Not meaningful
"""

# A prose heading first, then the table with per-cent and times suffixes and the unit printed below it.
ICRA_KFI = """Financial performance
Revenue grew in FY2026 on higher orders from the armed forces.
Key financial indicators (audited)
Standalone FY2025 FY2026 Q1 FY2027*
Operating income 210.1 250.4 61.0
PAT 24.8 30.2 7.1
OPBDIT/OI 18.2% 19.1% 17.5%
PAT/OI 11.8% 12.1% 11.6%
Total debt/TNW (times) 0.52 0.45 0.43
Interest coverage (times) 5.4x 6.1x 6.0x
Source: Company, ICRA Research; *unaudited
Amount in Rs. crore
"""


def kfi(records) -> dict[str, Decimal]:
    return {key: r.value for key, r in records.items() if key.startswith("rating.kfi.")}


def test_agency_key_financials_crisil_layout():
    res = extract(CRISIL_STYLE + CRISIL_KFI)
    rec = res.records
    assert kfi(rec) == {
        "rating.kfi.operating_income@FY2026": Decimal("250.40") * CR,
        "rating.kfi.operating_income@FY2025": Decimal("210.10") * CR,
        "rating.kfi.pat@FY2026": Decimal("30.20") * CR, "rating.kfi.pat@FY2025": Decimal("24.80") * CR,
        "rating.kfi.pat_margin@FY2026": Decimal("12.06"), "rating.kfi.pat_margin@FY2025": Decimal("11.80"),
        "rating.kfi.gearing@FY2026": Decimal("0.45"), "rating.kfi.gearing@FY2025": Decimal("0.52"),
        "rating.kfi.interest_coverage@FY2026": Decimal("6.10"), "rating.kfi.interest_coverage@FY2025": Decimal("5.40"),
    }
    assert "its own adjusted basis" in rec["rating.kfi.gearing@FY2026"].note  # the agency's basis is named
    assert rec["rating.kfi.pat@FY2026"].unit == "rupee" and rec["rating.kfi.pat_margin@FY2026"].unit == "percent"
    assert all(r.build_class is BuildClass.LICENSED for r in rec.values())
    assert res.problems == []


def test_agency_key_financials_care_layout():
    rec = extract(CARE_STYLE + CARE_KFI).records
    values = kfi(rec)
    assert values["rating.kfi.operating_income@FY2025"] == Decimal("180.25") * CR  # oldest year first
    assert values["rating.kfi.operating_income@FY2026"] == Decimal("220.60") * CR
    assert values["rating.kfi.ebitda@FY2026"] == Decimal("38.40") * CR
    assert values["rating.kfi.gearing@FY2026"] == Decimal("0.70")
    assert values["rating.kfi.interest_coverage@FY2025"] == Decimal("4.20")
    assert "rating.kfi.interest_coverage@FY2026" not in values  # "NM" holds its column and gives no value
    assert {r.period for k, r in rec.items() if k.startswith("rating.kfi.")} == {"FY2025", "FY2026"}  # no quarter


def test_agency_key_financials_icra_layout_skips_a_prose_heading():
    res = extract(CRISIL_STYLE + ICRA_KFI)
    values = kfi(res.records)
    assert values["rating.kfi.operating_income@FY2026"] == Decimal("250.4") * CR  # unit printed under the table
    assert values["rating.kfi.pat_margin@FY2025"] == Decimal("11.8")
    assert values["rating.kfi.gearing@FY2025"] == Decimal("0.52")
    assert values["rating.kfi.interest_coverage@FY2026"] == Decimal("6.1")
    assert not any(k.startswith("rating.kfi.ebitda") for k in values)  # OPBDIT/OI is a margin, not EBITDA
    assert res.problems == []


def test_agency_key_financials_never_guess_a_column_or_a_unit():
    res = extract(CRISIL_STYLE + "Key Financial Indicators\nParticulars 2026 2025\nOperating income 250.40 210.10\n"
                  "PAT margins % 12.06 11.80 10.10\n")
    assert kfi(res.records) == {}
    assert any("operating_income: no amount unit" in p for p in res.problems)
    assert any("pat_margin" in p and "3 figures for 2 columns" in p for p in res.problems)


@pytest.mark.parametrize(("header", "periods"), [
    ("As on / for the period ended March 31 Unit 2026 2025", ["FY2026", "FY2025"]),
    ("31-03-2025 (A) 31-03-2026 (A) Q1FY27 (UA)", ["FY2025", "FY2026", None]),
    ("Standalone FY2025 FY2026 Q1 FY2027*", ["FY2025", "FY2026", None]),
    ("Particulars Unit FY 25 (Actual) FY 24 (Actual)", ["FY2025", "FY2024"]),
    ("Mar-25 Mar-26 Jun-26", ["FY2025", "FY2026", None]),
    ("31-Mar-2026 30-Jun-2026", ["FY2026", None]),
    ("March 31, 2025 March 31, 2026 June 30, 2026", ["FY2025", "FY2026", None]),
    ("FY2025-26 FY2024-25", ["FY2026", "FY2025"]),
    ("2025-26 2024-25", ["FY2026", "FY2025"]),
    ("H1FY27 FY26 FY25", [None, "FY2026", "FY2025"]),
])
def test_agency_column_headings(header, periods):
    assert _kfi_periods(header) == periods
