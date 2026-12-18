"""The pipeline core on synthetic documents (Demo Optics): facts -> calculations -> policy -> exceptions."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from calc_fixtures import CR

from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.pipeline import PipelineError, RunRequest, RunState, assemble, public_only, write_outputs
from ipo_note.records import (
    IST,
    BuildClass,
    DocType,
    ExceptionStatus as St,
    ExtractedFieldRecord,
    ExtractionMethod,
    Resolution,
    ResolutionKind as K,
    ReviewerDecision,
    ComplianceStatus as S,
)
from ipo_note.settings import load_settings
from ipo_note.verify.facts import DocumentFields

D = Decimal
NOW = datetime(2026, 10, 14, 12, 0, tzinfo=IST)


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


def rec(key: str, value, note: str | None = None) -> ExtractedFieldRecord:
    """A record keyed as the readers key them: 'rhp.strengths#2' is row 2 of the strengths list."""
    field_id, _, row = key.partition("#")
    return ExtractedFieldRecord(field_id=field_id, name=field_id, value=value, method=ExtractionMethod.TEXT,
                                evidence_confidence=0.95, build_class=BuildClass.PUBLIC, row_label=row or None,
                                note=note)


# The issuer's own words, as the narrative reader quotes them (invented for the fictional issuer)
NARRATIVE = {
    "rhp.business_overview#1": "Demo Optics designs and manufactures precision optical lenses and coatings for defence "
                               "and industrial customers. Its products are made at one facility in Pune.",
    "rhp.business_overview#2": "It supplies 140 customers, including system integrators and equipment makers.",
    "rhp.strengths#1": "In-house design and coating capability across the optical value chain",
    "rhp.strengths#2": "Long-standing relationships with defence and industrial customers",
    "rhp.strategies#1": "Expand coating capacity at the Pune facility",
    "rhp.risk_factors#1": "We depend on a few customers for a large share of our revenue.",
    "rhp.risk_factors#2": "All our manufacturing takes place at one facility in Pune.",
    "rhp.industry_outlook#1": "The Indian precision optics market is expected to grow at a CAGR of 11.5% between "
                              "Fiscal 2026 and Fiscal 2031.",
    "rhp.industry_report": "Assessment of the Indian Precision Optics Market",
}
NARRATIVE_NOTES = {"rhp.industry_report": "commissioned and paid for by the issuer; prepared by Sample Research Private "
                                          "Limited"}


def demo_documents(*, lot_in_rhp=D(75), board="mainboard", opens: date | None = date(2026, 10, 15),
                   with_lot_in_nse: Decimal | None = D(75)) -> list[DocumentFields]:
    nse = {"issue.board": "mainboard" if board is None else board,
           "issue.price_band_low": D(190), "issue.price_band_high": D(200),
           "category.qib_net_shares": D(1_190_000), "category.net_offer_shares": D(5_000_000)}
    if opens is not None:
        nse["issue.open_date"] = opens
    if with_lot_in_nse is not None:
        nse["issue.lot_size"] = with_lot_in_nse
    rhp = {"rhp.company_name": "Demo Optics Limited", "rhp.face_value": D(10), "rhp.fresh_issue_shares": D(2_000_000),
           "rhp.fresh_issue_amount": D(400_000_000), "rhp.ofs_shares": D(4_000_000),
           "rhp.pre_issue_shares": D(18_000_000), "rhp.post_issue_shares": D(20_000_000),
           "issue.lot_size": lot_in_rhp, "rhp.incorporation_date": date(2020, 1, 15),
           "rhp.listing_exchanges": "BSE, NSE", "rhp.litigation_summary": "Against the company: 2 tax proceedings",
           "rhp.wilful_defaulter": False, "rhp.promoters": "Ravi Menon", **NARRATIVE}
    anchor = {"anchor.total_shares": D(1_785_000), "anchor.price": D(200)}
    return [DocumentFields("NSE-1", DocType.NSE_ISSUE_INFO, {k: rec(k, v) for k, v in nse.items()}),
            DocumentFields("RHP-1", DocType.RHP, {k: rec(k, v, NARRATIVE_NOTES.get(k)) for k, v in rhp.items()}),
            DocumentFields("ANCHOR-1", DocType.ANCHOR_LETTER, {k: rec(k, v) for k, v in anchor.items()})]


def request(**kw) -> RunRequest:
    kw.setdefault("reviewer", ReviewerInputs(application_amount=10 * CR))
    kw.setdefault("run_time", NOW)
    return RunRequest(**kw)


def test_a_run_goes_from_documents_to_findings(profile):
    result = assemble(demo_documents(), profile, request())
    assert result.board == "mainboard" and result.as_of == date(2026, 10, 15) and result.as_of_basis == "issue opening date"
    assert result.compliance.summary.outcome != "blocked"  # the demo policy states its version
    assert result.calc.value("allotment.application_amount#standard") == D(99_990_000)  # 499,950 shares at ₹200
    assert result.exception_summary.total == len(result.exceptions) > 0
    assert all(e.exception_id.startswith("EXC-") for e in result.exceptions)


def test_the_same_inputs_give_the_same_run_and_other_inputs_do_not(profile):
    one = assemble(demo_documents(), profile, request())
    two = assemble(demo_documents(), profile, request())
    assert one.fingerprint == two.fingerprint
    assert [e.model_dump() for e in one.exceptions] == [e.model_dump() for e in two.exceptions]
    bigger = assemble(demo_documents(), profile, request(reviewer=ReviewerInputs(application_amount=11 * CR)))
    assert bigger.fingerprint != one.fingerprint


def test_a_reviewers_selection_at_g1_changes_the_facts_the_run_uses(profile):
    docs = demo_documents(lot_in_rhp=D(75), with_lot_in_nse=D(70))
    first = assemble(docs, profile, request())
    conflict = next(e for e in first.exceptions if e.code == "sources_disagree" and e.subject == "issue.lot_size")
    assert conflict.status is St.OPEN and first.inputs.lot_size.value == D(75)  # the hierarchy proposes the prospectus
    assert first.facts.conflicts and first.inputs.lot_size.conflict  # calculations are marked provisional
    pick = Resolution(exception_id=conflict.exception_id, fingerprint=conflict.fingerprint, kind=K.SELECTED,
                      selected_value="NSE-1:issue.lot_size", source="exchange circular", resolved_by="Treasury analyst",
                      rationale="The exchange's lot is the one bids are accepted on.", resolved_at=NOW)
    second = assemble(docs, profile, request(state=RunState(resolutions=(pick,))))
    settled = next(e for e in second.exceptions if e.exception_id == conflict.exception_id)
    assert second.inputs.lot_size.value == D(70) and not second.inputs.lot_size.conflict
    assert settled.status is St.RESOLVED and second.facts.conflicts == []
    assert second.fingerprint != first.fingerprint


def test_a_choice_made_before_a_new_source_arrived_does_not_carry_over(profile):
    docs = demo_documents(lot_in_rhp=D(75), with_lot_in_nse=D(70))
    first = assemble(docs, profile, request())
    conflict = next(e for e in first.exceptions if e.code == "sources_disagree")
    pick = Resolution(exception_id=conflict.exception_id, fingerprint=conflict.fingerprint, kind=K.SELECTED,
                      selected_value="NSE-1:issue.lot_size", source="exchange circular", resolved_by="Treasury analyst",
                      rationale="The exchange's lot is the one bids are accepted on.", resolved_at=NOW)
    newer = [*docs, DocumentFields("AD-1", DocType.PRICE_BAND_AD, {"issue.lot_size": rec("issue.lot_size", D(80))})]
    again = assemble(newer, profile, request(state=RunState(resolutions=(pick,))))
    reopened = next(e for e in again.exceptions if e.exception_id == conflict.exception_id)
    assert reopened.status is St.REOPENED and reopened.blocks_approval
    assert again.inputs.lot_size.value == D(75) and again.inputs.lot_size.conflict  # back to the proposal, flagged


def test_the_gate_state_reaches_the_policy_and_the_findings(profile):
    decision = ReviewerDecision(test_id="MB-LEGAL", status=S.COMPLIANT, rationale="Read the litigation section in full.",
                                decided_by="Treasury analyst", decided_at=NOW, evidence=("RHP p.312",))
    result = assemble(demo_documents(), profile, request(state=RunState(decisions=(decision,),
                                                                         notes={"MB-MCAP": "Discussed with the head of DCM."})))
    legal = result.compliance.get("MB-LEGAL")
    assert legal.status is S.COMPLIANT and legal.decision.decided_by == "Treasury analyst"
    assert result.compliance.get("MB-MCAP").reviewer_note == "Discussed with the head of DCM."
    finding = next(e for e in result.exceptions if e.subject == "MB-LEGAL" and e.code == "manual_review")
    assert finding.status is St.RESOLVED and finding.resolution.source == "RHP p.312"


def test_the_state_survives_a_round_trip_through_json():
    decision = ReviewerDecision(test_id="MB-LEGAL", status=S.COMPLIANT, rationale="Read the litigation section in full.",
                                decided_by="Treasury analyst", decided_at=NOW)
    state = RunState(decisions=(decision,), notes={"MB-MCAP": "Discussed."})
    assert RunState.model_validate_json(state.model_dump_json()) == state


def test_the_board_comes_from_the_documents_or_is_asked_for(profile):
    docs = demo_documents(board="sme")
    assert assemble(docs, profile, request()).board == "sme"
    mismatch = assemble(docs, profile, request(board="mainboard"))
    assert any(e.code == "wrong_board" and e.blocks_approval for e in mismatch.exceptions)
    silent = [DocumentFields("RHP-1", DocType.RHP, {"rhp.face_value": rec("rhp.face_value", D(10))})]
    with pytest.raises(PipelineError, match="mainboard or an SME issue"):
        assemble(silent, profile, request())
    assert assemble(silent, profile, request(board="sme")).board == "sme"


def test_without_an_opening_date_the_run_date_is_used_and_said_so(profile):
    result = assemble(demo_documents(opens=None), profile, request())
    assert result.as_of == NOW.date() and "run date" in result.as_of_basis


def test_the_run_record_is_written_as_plain_json(profile, tmp_path):
    result = assemble(demo_documents(), profile, request())
    written = write_outputs(result, tmp_path / "run")
    assert sorted(p.name for p in written) == ["checks.json", "compliance.json", "exceptions.json", "metrics.json",
                                               "run.json"]
    run = json.loads((tmp_path / "run" / "run.json").read_text(encoding="utf-8"))
    assert run["fingerprint"] == result.fingerprint and run["board"] == "mainboard"
    assert run["exceptions"]["total"] == result.exception_summary.total
    assert json.loads((tmp_path / "run" / "exceptions.json").read_text(encoding="utf-8"))[0]["exception_id"]


def test_only_public_documents_may_reach_a_model():
    from test_exceptions import document

    docs = [document("A", DocType.RHP), document("B", DocType.INVESTMENT_POLICY, build_class=BuildClass.INTERNAL),
            document("C", DocType.REFERENCE_NOTE, build_class=BuildClass.RESTRICTED),
            document("D", DocType.RATING_RATIONALE, build_class=BuildClass.LICENSED)]
    assert [d.doc_id for d in public_only(docs)] == ["A"]
