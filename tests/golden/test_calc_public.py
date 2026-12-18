"""Golden test: the calculation engine on the reference IPO's public documents (needs the private data pack).

Only public-document values are asserted here. Values that depend on the bank's own figures or policy are tested
in the private answer-key folder, never in this repository.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pytest

from ipo_note.calc.engine import compute
from ipo_note.calc.inputs import ReviewerInputs, inputs_from_facts
from ipo_note.config.loader import load_profile
from ipo_note.extract.anchor import extract_anchor_letter
from ipo_note.extract.base import TextIndex
from ipo_note.extract.nse import extract_issue_information, extract_security_parameters
from ipo_note.extract.rhp import extract_rhp
from ipo_note.ingest.registry import DocumentRegistry
from ipo_note.parse.pdf_text import extract_pdf_text
from ipo_note.records import DocType, MetricStatus
from ipo_note.settings import load_settings
from ipo_note.verify.facts import DocumentFields, FactSet

pytestmark = pytest.mark.private

PARSERS = {
    DocType.NSE_ISSUE_INFO: lambda ix: extract_issue_information(ix).records,
    DocType.POST_ANCHOR_PARAMS: lambda ix: extract_security_parameters(ix).records,
    DocType.ANCHOR_LETTER: lambda ix: extract_anchor_letter(ix).result.records,
    DocType.RHP: lambda ix: extract_rhp(ix).records,
}


def r2(value: Decimal | None, places: str = "0.01") -> Decimal:
    assert value is not None
    return value.quantize(Decimal(places), rounding=ROUND_HALF_UP)


@pytest.fixture(scope="module")
def facts(private_settings, private_pack, tmp_path_factory):
    cache = private_settings.cache_root / "pages"
    registry = DocumentRegistry(tmp_path_factory.mktemp("reg-calc") / "registry.json")
    registry.ingest_folder(private_pack, cache)
    documents = []
    for record in registry.records:
        parser = PARSERS.get(record.doc_type)
        if parser is None:
            continue
        pdf = extract_pdf_text(private_pack / record.relative_path, sha256=record.sha256, cache_dir=cache)
        documents.append(DocumentFields(record.doc_id, record.doc_type, parser(TextIndex.build(record.doc_id, pdf))))
    assert {d.doc_type for d in documents} == set(PARSERS)
    return FactSet(documents)


@pytest.fixture(scope="module")
def result(facts):
    demo = load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))
    x = inputs_from_facts(facts)
    # The public maximum QIB bid value is used as the application; synthetic demo policy and bank parameters.
    r = ReviewerInputs(application_amount=x.max_bid_value_qib.value)
    return compute(x, r, policy=demo.policy, bank=demo.bank, board="mainboard")


def test_documents_agree(facts):
    assert facts.conflicts == []


def test_issue_structure(result):
    v = result.value
    assert v("issue.offer_shares@cap") == 12_174_046
    assert v("issue.post_issue_shares@cap") == 57_282_100
    assert v("issue.size@cap") == Decimal("8520922200")
    assert v("issue.size@floor#template") == Decimal("8095740590")
    assert v("issue.size@floor#standard") == Decimal("8094830590")
    assert v("valuation.market_cap@cap") == Decimal("40097470000")
    assert v("valuation.market_cap@floor") == Decimal("38092596500")
    assert v("issue.full_book@cap#template") == Decimal("5958422540")
    assert v("issue.full_book@cap#standard") == Decimal("5958423100")
    assert v("allotment.max_bid_shares#standard") == 8_512_014
    assert v("allotment.max_bid_amount#standard") == Decimal("5958409800")


def test_valuation_on_both_bases(result):
    v = result.value
    assert r2(v("valuation.eps#template"), "0.00001") == Decimal("8.88236")
    assert (r2(v("valuation.pe@cap#template")), r2(v("valuation.pe@floor#template"))) == (Decimal("78.81"), Decimal("74.87"))
    assert (r2(v("valuation.pe@cap#standard")), r2(v("valuation.pe@floor#standard"))) == (Decimal("78.83"), Decimal("74.89"))
    assert r2(v("valuation.pb@cap#standard")) == Decimal("7.25")
    assert [r2(v(f"valuation.peer_pe.{k}")) for k in ("highest", "lowest", "average", "median")] == [
        Decimal("117.74"), Decimal("45.70"), Decimal("81.62"), Decimal("83.92")]
    assert r2(v("valuation.premium_to_peer_median@cap")) == Decimal("-6.07")


def test_holding_and_free_float(result):
    v = result.value
    assert r2(v("holding.promoter_pre_pct")) == Decimal("18.58")
    assert r2(v("holding.promoter_post_pct@cap")) == Decimal("14.56")
    assert r2(v("holding.public_post_pct@cap#standard")) == Decimal("85.44")
    assert r2(v("holding.free_float_tradable@cap#standard")) == Decimal("14.88")
    assert r2(v("holding.free_float#template")) == Decimal("21.25")


def test_financial_ratios_reconcile_with_the_printed_figures(result):
    v = result.value
    assert r2(v("fin.pat_margin_on_total_income@FY2026")) == Decimal("13.75")  # the offer document's basis
    assert r2(v("fin.pat_margin@FY2026")) == Decimal("14.03")  # the Data Document's basis
    assert r2(v("fin.ronw_average@FY2026")) == Decimal("9.75")
    assert v("fin.profitable_years") == 3
    stub = result.metrics["fin.pat_margin@3M to 2026-06-30"]
    assert stub.status is MetricStatus.OK and "not annualised" in stub.note


def test_identity_checks(result):
    assert [c.check_id for c in result.failed_checks] == []
    unresolved = {c.check_id for c in result.unresolved_checks}
    assert unresolved == {"rhp.ronw_matches_statements@FY2024"}  # opening FY2023 net worth not in the summary
    for check_id in ("issue.categories_add_up", "issue.net_offer_matches_exchange", "allotment.max_bid_matches_exchange",
                     "allotment.max_bid_value_matches_exchange", "issue.post_shares_match_offer_document"):
        assert result.checks[check_id].passed is True, check_id


def test_thresholds_with_the_public_application(result):
    feasible = result.value("allotment.min_feasible_subscription")
    assert r2(feasible) == Decimal("3.50")  # the maximum bid alone subscribes the QIB portion 3.5 times
    assert result.value("allotment.threshold.open_offer") == 0


def test_repeat_run_gives_the_same_fingerprint(facts, result):
    demo = load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))
    x = inputs_from_facts(facts)
    again = compute(x, ReviewerInputs(application_amount=x.max_bid_value_qib.value), policy=demo.policy, bank=demo.bank,
                    board="mainboard")
    assert again.fingerprint == result.fingerprint
