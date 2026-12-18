"""RHP extraction on the synthetic "Demo Optics Limited" offer document and its edge-case variants."""

from datetime import date
from decimal import Decimal

import pytest

from ipo_note.extract.base import TextIndex
from ipo_note.extract.rhp import extract_rhp
from ipo_note.extract.rhp_company import display_name
from ipo_note.extract.rhp_sections import name_key
from ipo_note.records import FieldStatus
from fixtures_rhp import ADDRESS_FRAGMENTS, GENERAL_INFORMATION, PDF_OFFSET, SUMMARY_FINANCIALS, demo_rhp_pages
from helpers import pdftext

M = Decimal(10) ** 6  # the fixture prints amounts in ₹ million


def run(replace=None, drop=()):
    index = TextIndex.build("RHP-demo", pdftext(*demo_rhp_pages(replace, drop=drop)), drop_boilerplate=False)
    return extract_rhp(index), index


@pytest.fixture(scope="module")
def demo():
    return run()


def v(extraction, key):
    return extraction.records[key].value


# ------------------------------------------------------------------------------------------------ sections


def test_sections_found_from_the_contents_page(demo):
    x, _ = demo
    expected = {
        "risk_factors": 1, "the_offer": 2, "summary_financial_information": 3, "general_information": 4,
        "capital_structure": 5, "objects_of_the_offer": 6, "basis_for_offer_price": 7, "history": 9,
        "our_management": 10, "our_promoters": 11, "litigation": 12, "regulatory_disclosures": 13, "offer_structure": 14,
        "industry_overview": 15, "our_business": 16,
    }
    for key, printed in expected.items():
        span = x.sections.spans[key]
        assert (span.start_pdf, span.method) == (printed + PDF_OFFSET, "contents page, verified"), key
    assert x.sections.spans["basis_for_offer_price"].end_pdf == 8 + PDF_OFFSET  # runs on to the page before History
    assert x.sections.toc_pdf_page == 3
    assert x.problems == []


def test_sections_found_by_page_tops_without_a_contents_page():
    x, _ = run(drop=(3,))
    assert x.sections.toc_pdf_page is None
    assert x.sections.spans["capital_structure"].method == "page-top scan"
    assert x.sections.spans["capital_structure"].start_pdf == 5 + PDF_OFFSET - 1
    assert x.records["rhp.pre_issue_shares"].value == Decimal(18_000_000)


def test_contents_entry_one_page_off_is_corrected():
    x, _ = run({"CAPITAL STRUCTURE ................................................ 5":
                "CAPITAL STRUCTURE ................................................ 4"})
    span = x.sections.spans["capital_structure"]
    assert (span.start_pdf, span.method) == (5 + PDF_OFFSET, "contents page, verified one page off")


def test_missing_section_is_reported_and_its_fields_stay_missing():
    x, _ = run({"SUMMARY FINANCIAL INFORMATION .................................... 3":
                "SELECTED STATISTICAL DATA ........................................ 3",
                "3\nSUMMARY FINANCIAL INFORMATION\n": "3\nSELECTED STATISTICAL DATA\n"})
    assert "summary financial information section not found; financial rows left for review" in x.problems
    assert x.records["rhp.pat"].status is FieldStatus.MISSING
    assert x.records["rhp.pat"].value is None  # missing is never zero


# ------------------------------------------------------------------------------------------- offer terms


def test_offer_terms_of_a_mixed_issue(demo):
    x, _ = demo
    assert v(x, "rhp.fresh_issue_shares") == Decimal(2_000_000)
    assert v(x, "rhp.ofs_shares") == Decimal(4_000_000)
    assert v(x, "rhp.employee_reservation_shares") == Decimal(20_000)
    assert v(x, "rhp.pre_issue_shares") == Decimal(18_000_000)
    assert v(x, "rhp.post_issue_shares") == Decimal(20_000_000)
    assert v(x, "rhp.pre_issue_shares") + v(x, "rhp.fresh_issue_shares") == v(x, "rhp.post_issue_shares")
    # "will not receive any proceeds from the Offer for Sale" is about the sale portion only
    assert v(x, "rhp.offer_proceeds_to_company") is True
    assert v(x, "rhp.date") == date(2026, 10, 20)


def test_offer_for_sale_only():
    x, _ = run({
        "Fresh Issue(1) Up to 2,000,000 Equity Shares of face value of ₹10 each, aggregating to ₹[●] million\n": "",
        "Our Company will not receive any proceeds from the Offer for Sale. For the use of the Net\nProceeds of the Fresh "
        "Issue, see \"Objects of the Offer\" on page 6.": "Our Company will not receive any proceeds from the Offer.",
    })
    assert v(x, "rhp.fresh_issue_shares") == Decimal(0)
    assert v(x, "rhp.offer_proceeds_to_company") is False


def test_fresh_issue_stated_by_amount_is_never_zero_shares():
    x, _ = run({"Fresh Issue(1) Up to 2,000,000 Equity Shares of face value of ₹10 each, aggregating to ₹[●] million":
                "Fresh Issue(1) Up to [●] Equity Shares of face value of ₹10 each, aggregating up to ₹800.00 million"})
    assert v(x, "rhp.fresh_issue_amount") == Decimal(800) * M
    shares = x.records["rhp.fresh_issue_shares"]
    assert shares.value is None and shares.placeholder_flag and shares.is_missing
    assert v(x, "rhp.offer_proceeds_to_company") is True


def test_unreadable_fresh_issue_goes_to_review():
    x, _ = run({"Fresh Issue(1) Up to 2,000,000 Equity Shares": "Fresh Issue(1) Up to two million Equity Shares"})
    assert x.records["rhp.fresh_issue_shares"].status is FieldStatus.MISSING
    assert x.records["rhp.offer_proceeds_to_company"].status is FieldStatus.MISSING  # not guessed either way
    assert any("fresh issue is mentioned" in p for p in x.problems)


# ------------------------------------------------------------------------------------------- financials


def test_summary_financials_in_rupees_by_period(demo):
    x, _ = demo
    assert v(x, "rhp.net_worth@6M to 2026-09-30") == Decimal("2450.10") * M
    assert v(x, "rhp.net_worth@FY2026") == Decimal("2310.40") * M
    assert v(x, "rhp.equity_share_capital@FY2024") == Decimal("150.00") * M
    assert v(x, "rhp.revenue@FY2026") == Decimal("2880.60") * M
    assert v(x, "rhp.total_income@FY2025") == Decimal("2433.20") * M
    assert v(x, "rhp.pat@FY2024") == Decimal("210.45") * M  # wrapped label "Restated Profit for the / period/year"
    stub = x.records["rhp.pat@6M to 2026-09-30"]
    assert stub.value == Decimal("139.70") * M and "not annualised" in stub.note
    assert x.records["rhp.pat@FY2026"].row_label == "Restated Profit for the period/year"


def test_kpis_use_the_header_row_not_the_intro_sentence(demo):
    x, _ = demo
    assert v(x, "rhp.ebitda@FY2026") == Decimal("560.30") * M
    assert v(x, "rhp.ebitda@FY2024") == Decimal("402.10") * M  # the intro lists the periods oldest first
    assert v(x, "rhp.ebitda@6M to 2026-09-30") == Decimal("245.60") * M
    assert v(x, "rhp.ebitda_margin@6M to 2026-09-30") == Decimal("16.15")
    assert v(x, "rhp.pat_margin@FY2025") == Decimal("15.66")
    assert v(x, "rhp.roce@6M to 2026-09-30") == Decimal("7.12")
    assert v(x, "rhp.roe@FY2024") == Decimal("13.85")
    growth = x.records["rhp.revenue_growth@6M to 2026-09-30"]
    assert growth.value is None and growth.status is FieldStatus.NOT_APPLICABLE
    assert x.records["rhp.ebitda@FY2026"].unit == "rupee" and x.records["rhp.roe@FY2026"].unit == "percent"


# ------------------------------------------------------------- statements: assets, cash flows, contingencies

STUB = "6M to 2026-09-30"


def test_statement_rows_by_period(demo):
    x, _ = demo
    assert v(x, "rhp.total_assets@FY2026") == Decimal("3536.50") * M
    assert v(x, f"rhp.total_liabilities@{STUB}") == Decimal("1264.10") * M
    assert v(x, "rhp.borrowings_short_term@FY2025") == Decimal("250.75") * M
    assert v(x, "rhp.lease_liabilities_long_term@FY2024") == Decimal("52.30") * M
    assert v(x, "rhp.cash_and_bank@FY2024") == Decimal("80.10") * M
    assert v(x, "rhp.other_bank_balances@FY2026") == Decimal("35.00") * M  # never taken for cash and equivalents
    assert v(x, "rhp.inventories@FY2025") == Decimal("350.10") * M
    assert v(x, "rhp.trade_receivables@FY2026") == Decimal("690.30") * M
    assert v(x, "rhp.depreciation@FY2025") == Decimal("87.10") * M
    assert v(x, "rhp.pbt@FY2024") == Decimal("281.20") * M
    assert v(x, "rhp.cfo@FY2026") == Decimal("-120.40") * M  # printed in brackets
    assert v(x, "rhp.cfi@FY2026") == Decimal("-150.20") * M
    assert v(x, "rhp.cff@FY2025") == Decimal("-14.80") * M
    assert v(x, "rhp.net_change_in_cash@FY2024") == Decimal("10.10") * M
    assert v(x, f"rhp.cash_opening@{STUB}") == Decimal("120.45") * M
    closing = x.records["rhp.cash_closing@FY2026"]
    assert closing.value == Decimal("120.45") * M
    assert closing.row_label == "Cash and cash equivalents at the end of the period/year"  # a wrapped label
    assert x.problems == []


def test_a_dash_in_a_statement_is_not_applicable_never_zero(demo):
    x, _ = demo
    dash = x.records["rhp.borrowings_long_term@FY2024"]
    assert dash.value is None and dash.status is FieldStatus.NOT_APPLICABLE and dash.note.startswith("printed -")


def test_finance_costs_come_from_the_profit_and_loss_statement(demo):
    x, _ = demo
    assert v(x, "rhp.finance_costs@FY2026") == Decimal("52.60") * M  # the cash flow statement's line says 51.80
    assert v(x, f"rhp.finance_costs@{STUB}") == Decimal("28.40") * M


def test_finance_costs_paid_are_never_taken_for_the_expense():
    x, _ = run({"Finance Costs 28.40 52.60 41.30 35.80": "Interest and other borrowing costs 28.40 52.60 41.30 35.80"})
    assert x.records["rhp.finance_costs"].status is FieldStatus.MISSING
    assert not any(key.startswith("rhp.finance_costs@") for key in x.records)


def test_contingent_liabilities_total_not_the_standard_number(demo):
    x, _ = demo
    total = x.records[f"rhp.contingent_liabilities@{STUB}"]
    assert total.value == Decimal("354.00") * M and total.row_label == "Total"  # "Ind AS 37" above is prose


def test_contingent_liabilities_printed_after_the_section():
    block = SUMMARY_FINANCIALS[SUMMARY_FINANCIALS.index("Summary of Contingent Liabilities"):]
    x, _ = run({block: "", GENERAL_INFORMATION: GENERAL_INFORMATION + block})  # on the next section's page
    assert v(x, f"rhp.contingent_liabilities@{STUB}") == Decimal("354.00") * M


def test_a_single_contingent_liability_printed_without_a_total():
    x, _ = run({"Claims against the Company not acknowledged as debts 95.60\nDisputed tax demands 48.00\nTotal 354.00\n": ""})
    assert v(x, f"rhp.contingent_liabilities@{STUB}") == Decimal("210.40") * M


def test_a_missing_statement_row_is_missing_not_nil():
    x, _ = run({"Bank balances other than cash and cash equivalents 40.00 35.00 30.00 25.00\n": ""})
    assert x.records["rhp.other_bank_balances"].status is FieldStatus.MISSING


def test_eps_ronw_nav_and_industry_pe(demo):
    x, _ = demo
    assert v(x, "rhp.face_value") == Decimal(10)
    assert (v(x, "rhp.eps_basic@FY2026"), v(x, "rhp.eps_diluted@FY2026")) == (Decimal("18.34"), Decimal("18.20"))
    assert v(x, "rhp.eps_diluted@6M to 2026-09-30") == Decimal("7.70")
    assert "not annualised" in x.records["rhp.eps_diluted@6M to 2026-09-30"].note
    assert v(x, "rhp.ronw@FY2025") == Decimal("21.07")
    assert v(x, "rhp.nav_per_share@FY2026") == Decimal("128.36")
    assert v(x, "rhp.nav_per_share@as at 2026-09-30") == Decimal("136.12")
    assert (v(x, "rhp.industry_pe_highest"), v(x, "rhp.industry_pe_lowest"), v(x, "rhp.industry_pe_average")) == (
        Decimal("64.20"), Decimal("28.50"), Decimal("45.78"))
    # EPS and NAV follow from the statements (a check the calculation engine repeats)
    assert (v(x, "rhp.pat@FY2026") / Decimal(18_000_000)).quantize(Decimal("0.01")) == v(x, "rhp.eps_basic@FY2026")
    assert (v(x, "rhp.net_worth@FY2026") / Decimal(18_000_000)).quantize(Decimal("0.01")) == v(x, "rhp.nav_per_share@FY2026")


def test_peer_table(demo):
    x, _ = demo
    names = [p["name"] for p in x.peers]
    assert names == ["Our Company", "Sample Lenses Limited", "Example Photonics Limited", "Demo Vision Systems Limited"]
    assert x.peers[0]["is_issuer"] and not any(p["is_issuer"] for p in x.peers[1:])
    price = x.records["rhp.peers.price#Our Company"]
    assert price.status is FieldStatus.NOT_APPLICABLE and "not yet listed" in price.note
    assert v(x, "rhp.peers.revenue#Sample Lenses Limited") == Decimal("4120.50") * M
    assert v(x, "rhp.peers.pe#Demo Vision Systems Limited") == Decimal("64.20")
    assert v(x, "rhp.peers_price_date") == date(2026, 10, 16)
    listed = [p["pe"] for p in x.peers if not p["is_issuer"]]
    assert max(listed) == v(x, "rhp.industry_pe_highest") and min(listed) == v(x, "rhp.industry_pe_lowest")
    assert (sum(listed) / len(listed)).quantize(Decimal("0.01")) == v(x, "rhp.industry_pe_average")


def test_peer_pe_that_does_not_match_price_over_eps_is_flagged():
    x, _ = run({"812.40 44.64": "812.40 45.64"})
    assert "peer Sample Lenses Limited: printed P/E 45.64 but price / diluted EPS = 44.64" in x.problems


# -------------------------------------------------------------------------------------------- company


def test_identity_listing_and_incorporation(demo):
    x, _ = demo
    name = x.records["rhp.company_name"]
    assert name.value == "Demo Optics Limited" and "DEMO OPTICS LIMITED" in name.note
    assert v(x, "rhp.cin") == "U33100MH2012PLC123456"
    assert v(x, "rhp.promoters") == "Meera Kalvani; Rohan Teskar"
    assert v(x, "rhp.listing_exchanges") == "BSE, NSE"
    assert v(x, "rhp.in_principle_approval_date") == date(2026, 9, 25)
    assert v(x, "rhp.designated_exchange") == "NSE"
    incorporation = x.records["rhp.incorporation_date"]
    assert incorporation.value == date(2012, 3, 5) and incorporation.note == "matches the year in the CIN"
    assert v(x, "rhp.original_name") == "Demo Optics Private Limited"
    assert v(x, "rhp.eligibility_regulation") == "Regulation 6(1)"
    assert v(x, "rhp.anchor_lock_in") == "50% for 90 days and 50% for 30 days from allotment"
    assert v(x, "rhp.objects").startswith("to fund capital expenditure of ₹420.00 million")
    for field_id in ("rhp.wilful_defaulter", "rhp.debarred", "rhp.fugitive_offender"):
        assert v(x, field_id) is False, field_id


def test_incorporation_year_that_contradicts_the_cin_is_flagged():
    x, _ = run({"dated March 5, 2012, issued": "dated March 5, 2011, issued"})
    assert "rhp.incorporation_date: the CIN gives 2012 but the document says 2011" in x.problems


def test_a_missing_declaration_is_never_assumed():
    x, _ = run({"(2) none of our Promoters or Directors have been declared as a Fugitive Economic\nOffender.":
                "(2) our Promoters have no other disclosures."})
    record = x.records["rhp.fugitive_offender"]
    assert record.value is None and record.status is FieldStatus.MISSING


def test_shareholding_pattern(demo):
    x, _ = demo
    assert v(x, "rhp.promoter_group_pre_shares") == Decimal(9_900_000)
    assert v(x, "rhp.promoter_pre_issue_pct") == Decimal("55.00")
    post = x.records["rhp.promoter_post_issue_pct"]
    assert post.placeholder_flag and post.value is None and "calculation engine" in post.note


def test_named_holders_that_do_not_add_up_to_row_a_are_flagged():
    x, _ = run({"3. Kalvani Family Trust 900,000 5.00": "3. Kalvani Family Trust 800,000 4.44"})
    assert any("add up to 9,800,000" in p for p in x.problems)


def test_selling_shareholders_add_up_and_are_typed(demo):
    x, _ = demo
    sellers = {s["name"]: (s["shares"], s["type"]) for s in x.sellers}
    assert sellers == {
        "Meera Kalvani": (Decimal(1_000_000), "promoter"),
        "Rohan Teskar": (Decimal(500_000), "promoter"),
        "Kalvani Family Trust": (Decimal(300_000), "promoter_group"),  # name wraps over two lines
        "Sample Ventures Fund I": (Decimal(1_500_000), "investor"),
        "Example Capital LLP": (Decimal(700_000), "investor"),  # footnote mark removed
    }
    assert sum(s for s, _ in sellers.values()) == v(x, "rhp.ofs_shares")
    assert v(x, "rhp.promoter_group_ofs_shares") == Decimal(1_800_000)


def test_selling_shareholders_that_do_not_add_up_are_flagged():
    x, _ = run({"Up to 700,000 Equity Shares bearing": "Up to 600,000 Equity Shares bearing"})
    assert "selling shareholders add up to 3,900,000 shares; the offer for sale is 4,000,000 (authority for the offer)" in x.problems


def test_board_is_read_without_private_details(demo):
    x, index = demo
    directors = {d["name"]: d for d in x.directors}
    assert list(directors) == ["Meera Kalvani", "Rohan Teskar", "Nikhil Varadan", "Farah Quadri", "Suresh Pallikal", "Latha Moorthy"]
    assert directors["Rohan Teskar"]["designation"] == "Whole-time Director and Chief Technology Officer"
    assert directors["Nikhil Varadan"]["designation"] == "Non-Executive Director"
    assert sum(d["independent"] for d in directors.values()) == 3
    assert directors["Meera Kalvani"]["since"] == date(2012, 3, 5)
    assert v(x, "rhp.board_size") == Decimal(6)
    for record in x.records.values():  # addresses, birth dates and DINs never reach a record
        text = " ".join(str(part) for part in (record.value, record.note, record.citation.quote if record.citation else ""))
        assert not any(fragment in text for fragment in ADDRESS_FRAGMENTS), record.field_id
    for director in x.directors:
        assert set(director) == {"name", "designation", "independent", "since"}


def test_board_size_that_does_not_match_the_table_is_flagged():
    x, _ = run({"our Board has six Directors": "our Board has seven Directors"})
    assert "the text says 7 directors but the board table lists 6" in x.problems


def test_litigation_table(demo):
    x, _ = demo
    company = next(r for r in x.litigation if (r["direction"], r["party"]) == ("against", "Company"))
    assert (company["criminal"], company["tax"], company["material_civil"]) == (Decimal(0), Decimal(2), Decimal(1))
    assert company["disciplinary"] is None  # printed N.A.
    assert company["amount"] == Decimal("12.40") * M  # the footnote mark sits between the last two cells
    assert x.records["rhp.litigation.disciplinary#Against our Company"].status is FieldStatus.NOT_APPLICABLE
    assert v(x, "rhp.litigation_summary") == (
        "Against the company: 2 tax proceedings, 1 material civil litigation (₹1.24 crore involved, to the extent "
        "quantifiable); against the promoters: 1 tax proceeding (₹0.09 crore involved, to the extent quantifiable)")


# ---------------------------------------------------------------------------------------------- whole run


def test_every_citation_quote_is_on_its_page(demo):
    x, index = demo
    for key, record in x.records.items():
        if record.citation is not None:
            assert index.verify_citation(record.citation), key
            assert record.citation.document_id == "RHP-demo"


def test_values_are_never_guessed(demo):
    x, _ = demo
    for key, record in x.records.items():
        if record.value is None:
            assert record.status in (FieldStatus.MISSING, FieldStatus.NOT_APPLICABLE), key
        if record.placeholder_flag:
            assert record.is_missing, key


def test_name_helpers():
    assert display_name("DEMO OPTICS (INDIA) LIMITED") == "Demo Optics (India) Limited"
    assert display_name("BANK OF DEMO AND SAMPLE LIMITED") == "Bank of Demo and Sample Limited"
    assert display_name("ANITA D’MELLO") == "Anita D’Mello"
    assert display_name("Sample Lenses Limited") == "Sample Lenses Limited"
    assert name_key("Kalvani Family\nTrust*") == name_key("kalvani family trust")
    assert name_key("Anita D’Mello") == name_key("ANITA D'MELLO")
