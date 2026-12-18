"""Cross-document fact assembly: source hierarchy, conflicts, superseded filings and placeholders."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from calc_fixtures import CR

from ipo_note.calc.engine import compute
from ipo_note.calc.inputs import ReviewerInputs, inputs_from_facts
from ipo_note.records import BuildClass, DocType, ExtractedFieldRecord, ExtractionMethod, FieldStatus
from ipo_note.verify.facts import DocumentFields, FactSet, FactStatus

D = Decimal


def rec(field_id: str, value, *, unit: str | None = None, period: str | None = None, placeholder: bool = False,
        status: FieldStatus = FieldStatus.PENDING, note: str | None = None) -> ExtractedFieldRecord:
    return ExtractedFieldRecord(field_id=field_id, name=field_id, value=value, unit=unit, period=period,
                                method=ExtractionMethod.TEXT, evidence_confidence=0.95, placeholder_flag=placeholder,
                                status=status, build_class=BuildClass.PUBLIC, note=note)


def doc(doc_id: str, doc_type: DocType, *records: tuple[str, ExtractedFieldRecord], dated: date | None = None):
    return DocumentFields(doc_id, doc_type, dict(records), dated)


def test_agreement_across_documents_and_concepts():
    facts = FactSet([
        doc("RHP-1", DocType.RHP, ("rhp.ofs_shares", rec("rhp.ofs_shares", D(4_000_000)))),
        doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.ofs_shares", rec("issue.ofs_shares", D(4_000_000)))),
    ])
    fact = facts.get("rhp.ofs_shares")
    assert fact.status is FactStatus.AGREED and fact.chosen.doc_id == "RHP-1"
    assert len(fact.candidates) == 2 and facts.conflicts == []


def test_conflict_is_proposed_by_rank_and_never_silent():
    facts = FactSet([
        doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.ofs_shares", rec("issue.ofs_shares", D(4_100_000)))),
        doc("RHP-1", DocType.RHP, ("rhp.ofs_shares", rec("rhp.ofs_shares", D(4_000_000)))),
    ])
    fact = facts.get("rhp.ofs_shares")
    assert fact.status is FactStatus.CONFLICT
    assert fact.value == 4_000_000 and fact.chosen.doc_type is DocType.RHP  # rank 1 proposes
    assert [c.doc_id for c in fact.disagreeing] == ["NSE-1"]
    q = facts.q("rhp.ofs_shares", "offer-for-sale shares", "shares")
    assert q.conflict and q.value == 4_000_000


def test_conflicting_input_makes_dependent_metrics_provisional():
    facts = FactSet([
        doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.ofs_shares", rec("issue.ofs_shares", D(4_100_000))),
            ("issue.price_band_high", rec("issue.price_band_high", D(200)))),
        doc("RHP-1", DocType.RHP, ("rhp.ofs_shares", rec("rhp.ofs_shares", D(4_000_000))),
            ("rhp.fresh_issue_shares", rec("rhp.fresh_issue_shares", D(0)))),
    ])
    res = compute(inputs_from_facts(facts), ReviewerInputs())
    note = res.metrics["issue.offer_shares@cap"].note
    assert "provisional" in note and "offer-for-sale shares" in note
    assert "provisional" in res.metrics["issue.ofs_amount@cap"].note  # carried through a derived input


def test_later_filing_of_the_same_rank_supersedes_an_amended_band():
    facts = FactSet([
        doc("AD-1", DocType.PRICE_BAND_AD, ("issue.price_band_high", rec("issue.price_band_high", D(700))),
            dated=date(2026, 10, 10)),
        doc("AD-2", DocType.PRICE_BAND_AD, ("issue.price_band_high", rec("issue.price_band_high", D(690))),
            dated=date(2026, 10, 12)),
    ])
    fact = facts.get("issue.price_band_high")
    assert fact.status is FactStatus.SUPERSEDED and fact.value == 690
    assert "AD-1" in fact.note and facts.conflicts == []


def test_placeholder_in_the_offer_document_never_counts_as_a_value():
    facts = FactSet([
        doc("RHP-1", DocType.RHP, ("issue.price_band_high", rec("issue.price_band_high", None, placeholder=True))),
        doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.price_band_high", rec("issue.price_band_high", D(700)))),
    ])
    fact = facts.get("issue.price_band_high")
    assert fact.status is FactStatus.SINGLE and fact.value == 700 and fact.chosen.doc_id == "NSE-1"
    only_placeholder = FactSet([doc("RHP-1", DocType.RHP, ("rhp.post_issue_shares",
                                                           rec("rhp.post_issue_shares", None, placeholder=True)))])
    q = only_placeholder.q("rhp.post_issue_shares", "post-issue shares")
    assert q.value is None and "placeholder" in q.note


def test_stated_not_applicable_is_kept_apart_from_missing():
    facts = FactSet([doc("RHP-1", DocType.RHP, ("rhp.peers.ronw#Peer A", rec("rhp.peers.ronw", None,
                                                                             status=FieldStatus.NOT_APPLICABLE,
                                                                             note="the document prints 'NA'")))])
    assert facts.get("rhp.peers.ronw#Peer A").status is FactStatus.NOT_APPLICABLE
    assert "not applicable" in facts.q("rhp.peers.ronw#Peer A", "RoNW").note
    assert facts.q("rhp.nothing", "absent").note == "not found in any document"


def test_anchor_filing_is_the_primary_source_for_anchor_data():
    facts = FactSet([
        doc("NSE-2", DocType.POST_ANCHOR_PARAMS, ("category.anchor_shares", rec("category.anchor_shares", D(1_785_000)))),
        doc("ANCHOR-1", DocType.ANCHOR_LETTER, ("anchor.total_shares", rec("anchor.total_shares", D(1_785_075)))),
    ])
    fact = facts.get("anchor.total_shares")
    assert fact.status is FactStatus.CONFLICT and fact.chosen.doc_id == "ANCHOR-1"


def test_text_wording_differences_are_not_conflicts():
    facts = FactSet([
        doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.registrar", rec("issue.registrar", "KFin Technologies Limited"))),
        doc("NSE-2", DocType.POST_ANCHOR_PARAMS, ("issue.registrar", rec("issue.registrar", "KFIN TECHNOLOGIES LTD."))),
    ])
    fact = facts.get("issue.registrar")
    assert fact.status is not FactStatus.CONFLICT and fact.disagreeing


def test_periodic_and_row_keys():
    facts = FactSet([doc("RHP-1", DocType.RHP,
                         ("rhp.pat@FY2026", rec("rhp.pat", D(40 * CR), unit="rupee", period="FY2026")),
                         ("rhp.pat@FY2025", rec("rhp.pat", D(30 * CR), unit="rupee", period="FY2025")))])
    assert set(facts.by_period("rhp.pat")) == {"FY2026", "FY2025"}
    assert facts.q("rhp.pat@FY2026", "PAT").value == 40 * CR


def test_records_survive_a_json_round_trip_with_their_types():
    original = rec("rhp.pat", D("-177370000.00"), unit="rupee", period="3M to 2026-06-30")
    dated = rec("rhp.date", date(2026, 10, 10))
    for record in (original, dated, rec("rhp.objects", "text"), rec("rhp.debarred", False)):
        back = ExtractedFieldRecord.model_validate(json.loads(record.model_dump_json()))
        assert back == record and type(back.value) is type(record.value)
