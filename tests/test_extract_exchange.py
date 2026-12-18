from datetime import date, datetime
from decimal import Decimal

from ipo_note.extract.anchor import extract_anchor_letter
from ipo_note.extract.base import TextIndex
from ipo_note.extract.nse import extract_issue_information, extract_security_parameters, to_24h
from ipo_note.records import IST, BuildClass, FieldStatus
from fixtures_text import ANCHOR_PAGES, NSE_ISSUE_PAGES, NSE_PARAMS_PAGES
from helpers import pdftext


def _index(doc_id, pages):
    return TextIndex.build(doc_id, pdftext(*pages))


def test_to_24h():
    assert to_24h("4:00 P.M.") == "16:00"
    assert to_24h("12:30 pm") == "12:30"
    assert to_24h("12 AM") == "00:00"
    assert to_24h("13:00 PM") is None


def test_issue_information_page():
    result = extract_issue_information(_index("NSEINFO-demo", NSE_ISSUE_PAGES))
    v = result.value
    assert result.problems == []
    assert v("issue.symbol") == "DEMOOPT"
    assert (v("issue.open_date"), v("issue.close_date")) == (date(2026, 11, 2), date(2026, 11, 4))
    assert (v("issue.price_band_low"), v("issue.price_band_high")) == (Decimal(390), Decimal(410))
    assert v("issue.employee_discount") == Decimal(20)
    assert v("issue.face_value") == Decimal(10)
    assert v("issue.tick_size") == Decimal(1)
    assert v("issue.lot_size") == Decimal(36) and v("issue.min_order_shares") == Decimal(36)
    assert v("issue.max_retail_amount") == Decimal(200000)
    assert v("issue.max_employee_amount") == Decimal(500000)
    assert v("issue.max_bid_qty_qib") == Decimal(4185972)
    assert v("issue.max_bid_qty_nib") == Decimal(2989980)
    assert v("issue.fresh_issue_shares") == Decimal(2000000)
    assert v("issue.ofs_shares") == Decimal(4000000)
    assert v("issue.employee_reservation_shares") == Decimal(20000)
    assert v("issue.anchor_portion_shares") == Decimal(1794000)  # phrase split by a page break and navigation text
    assert v("issue.brlms") == "Demo Capital Limited and Sample Securities Limited"
    assert v("issue.sponsor_banks") == "Example Bank Limited"
    assert v("issue.registrar") == "Demo Registry Services Limited"
    assert v("issue.type") == "100% Book Building"
    assert result.snapshot is not None
    assert result.snapshot.retrieved_at == datetime(2026, 11, 2, 11, 5, tzinfo=IST)
    assert "symbol=DEMOOPT" in result.snapshot.source_url
    for record in result.records.values():
        assert record.status is not FieldStatus.MISSING, record.field_id
        assert record.citation is not None and record.citation.document_id == "NSEINFO-demo"
        assert record.evidence_confidence >= 0.9, record.field_id
        assert record.build_class is BuildClass.PUBLIC


def test_qib_max_bid_matches_issue_arithmetic():
    """Cross-check used later by the verifier: floor((issue - employee - anchor) / lot) x lot."""
    v = extract_issue_information(_index("NSEINFO-demo", NSE_ISSUE_PAGES)).value
    issue = v("issue.fresh_issue_shares") + v("issue.ofs_shares")
    net = issue - v("issue.employee_reservation_shares") - v("issue.anchor_portion_shares")
    lot = v("issue.lot_size")
    assert (net // lot) * lot == v("issue.max_bid_qty_qib")


def test_security_parameters_page():
    result = extract_security_parameters(_index("NSEPARAM-demo", NSE_PARAMS_PAGES))
    v = result.value
    assert result.problems == []
    assert v("issue.board") == "mainboard"
    assert v("issue.qib_nib_close_date") == date(2026, 11, 4) and v("issue.qib_nib_close_time") == "16:00"
    assert v("category.qib_net_shares") == Decimal(1196000)
    assert v("category.anchor_shares") == Decimal(1794000)
    assert v("category.nib_total_shares") == Decimal(897000)
    assert v("category.nib_big_shares") + v("category.nib_small_shares") == v("category.nib_total_shares")
    assert v("category.retail_shares") == Decimal(2093000)
    assert v("category.employee_shares") == Decimal(20000)
    assert v("category.net_offer_shares") == Decimal(4206000)
    parts = ("category.qib_net_shares", "category.nib_total_shares", "category.retail_shares", "category.employee_shares")
    assert sum(v(k) for k in parts) == v("category.net_offer_shares")
    assert v("category.basis_price") == Decimal(410)
    assert v("issue.max_bid_value_qib") == v("issue.max_bid_qty_qib") * v("category.basis_price")
    assert v("issue.max_bid_value_nib") == v("issue.max_bid_qty_nib") * v("category.basis_price")
    assert v("rule.qib_nib_bids_irrevocable") is True
    assert result.records["rule.qib_nib_bids_irrevocable"].citation.pdf_page == 3


def test_missing_labels_give_missing_fields_not_defaults():
    result = extract_issue_information(_index("NSEINFO-empty", ["An unrelated page with no labels at all."]))
    assert result.records["issue.lot_size"].status is FieldStatus.MISSING
    assert result.records["issue.lot_size"].value is None
    assert result.records["issue.price_band_high"].status is FieldStatus.MISSING


def test_anchor_letter_tables_and_statements():
    extraction = extract_anchor_letter(_index("ANCHOR-demo", ANCHOR_PAGES))
    v = extraction.result.value
    assert extraction.result.problems == []
    assert v("anchor.letter_date") == date(2026, 11, 3) and v("anchor.allocation_date") == date(2026, 11, 3)
    assert v("anchor.total_shares") == Decimal(400000)
    assert v("anchor.price") == Decimal("410.00") and v("anchor.share_premium") == Decimal("400.00")
    assert (v("anchor.mf_shares"), v("anchor.mf_pct"), v("anchor.mf_count"), v("anchor.mf_schemes")) == (
        Decimal(260000), Decimal("65.00"), Decimal(2), Decimal(3),
    )
    assert (v("anchor.insurance_shares"), v("anchor.insurance_count")) == (Decimal(90000), Decimal(1))
    assert v("anchor.rhp_date_referenced") == date(2026, 10, 28)
    assert (v("anchor.ad_date_referenced"), v("anchor.ad_published_referenced")) == (date(2026, 10, 28), date(2026, 10, 29))
    kinds = [t.kind for t in extraction.tables]
    assert kinds == ["all", "mutual_funds", "insurance"]
    main = extraction.tables[0]
    assert [r.serial for r in main.rows] == [1, 2, 3, 4, 5]
    assert main.rows[1].name == "DEMO MUTUAL FUND - DEMO SMALL CAP FUND"  # wrapped name joined
    assert v("anchor.allocation_rows") == Decimal(5)


def test_anchor_letter_arithmetic_errors_are_reported():
    broken = ANCHOR_PAGES[0].replace("80,000 20.00% 410.00 3,28,00,000.00", "80,000 20.00% 410.00 3,28,00,001.00")
    problems = extract_anchor_letter(_index("ANCHOR-bad", [broken, ANCHOR_PAGES[1]])).result.problems
    assert any("x 410.00 != printed amount" in p for p in problems)
    assert any("rows add to ₹" in p for p in problems)
