"""The exceptions inbox on synthetic data: seven categories, severities, resolutions and what reopens them."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from calc_fixtures import CR, demo_inputs, q
from test_policy import AS_OF, adopting, demo_facts, evaluate as evaluate_policy_demo

from ipo_note.calc.engine import CalcResult, compute
from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.policy.engine import PolicyContext
from ipo_note.records import (
    IST,
    BuildClass,
    CheckRecord,
    ComplianceStatus as S,
    DocType,
    DocumentRecord,
    ExceptionCategory as C,
    ExceptionStatus as St,
    ExtractedFieldRecord,
    ExtractionMethod,
    FieldStatus,
    Resolution,
    ResolutionKind as K,
    ReviewerDecision,
    SnapshotRecord,
)
from ipo_note.settings import load_settings
from ipo_note.verify.exceptions import (
    ExceptionContext,
    ExceptionError,
    acknowledge_info,
    apply_resolutions,
    build_exceptions,
    source_selections,
    summarize,
)
from ipo_note.verify.facts import DocumentFields, FactSet, FactStatus

D = Decimal
NOW = datetime(2026, 10, 14, 12, 0, tzinfo=IST)


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


def rec(field_id: str, value, *, placeholder: bool = False, confidence: float = 0.95, note: str | None = None,
        status: FieldStatus = FieldStatus.PENDING) -> ExtractedFieldRecord:
    return ExtractedFieldRecord(field_id=field_id, name=field_id, value=value, method=ExtractionMethod.TEXT,
                                evidence_confidence=confidence, placeholder_flag=placeholder, status=status,
                                build_class=BuildClass.PUBLIC, note=note)


def doc(doc_id: str, doc_type: DocType, *records: tuple[str, ExtractedFieldRecord]) -> DocumentFields:
    return DocumentFields(doc_id, doc_type, dict(records))


def ctx(**kw) -> ExceptionContext:
    kw.setdefault("board", "mainboard")
    kw.setdefault("as_of", NOW)
    kw.setdefault("bank_params_age_days", 15)
    return ExceptionContext(**kw)


def build(profile, facts, *, r=None, x=None, compliance=None, calc=None, **kw):
    x = x or demo_inputs()
    r = r or ReviewerInputs(application_amount=10 * CR)
    calc = calc or compute(x, r, policy=profile.policy, bank=profile.bank, board="mainboard")
    return build_exceptions(facts, profile.fields, calc, x, r, compliance, ctx(**kw))


def by_code(found, code, subject=None):
    hits = [e for e in found if e.code == code and (subject is None or e.subject == subject)]
    assert len(hits) == 1, [(e.code, e.subject) for e in found if e.code == code]
    return hits[0]


def resolution(exc, kind=K.ACCEPTED, **kw) -> Resolution:
    kw.setdefault("rationale", "Read the source and agree with it.")
    kw.setdefault("resolved_by", "Treasury analyst")
    kw.setdefault("resolved_at", NOW)
    return Resolution(exception_id=exc.exception_id, fingerprint=exc.fingerprint, kind=kind, **kw)


LOT_CONFLICT = FactSet([
    doc("RHP-1", DocType.RHP, ("issue.lot_size", rec("issue.lot_size", D(75)))),
    doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.lot_size", rec("issue.lot_size", D(70)))),
])


# ------------------------------------------------------------------------------- 1 missing fields


def test_missing_critical_field_is_critical_and_names_where_it_looked(profile):
    facts = FactSet([doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.lot_size", rec("issue.lot_size", D(75))))])
    found = build(profile, facts)
    cap = by_code(found, "missing_field", "issue.price_band_high")
    assert cap.category is C.MISSING_FIELD and cap.severity == "critical" and cap.blocks_approval
    assert "nse_issue_information" in cap.detail
    symbol = by_code(found, "missing_field", "issue.symbol")
    assert symbol.severity == "major" and not symbol.blocks_approval  # mandatory, not critical


def test_a_field_whose_documents_were_not_supplied_is_one_missing_document_not_many_fields(profile):
    facts = FactSet([doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.lot_size", rec("issue.lot_size", D(75))))])
    found = build(profile, facts)
    assert not [e for e in found if e.subject.startswith("rating.") and e.code == "missing_field"]
    rating = by_code(found, "missing_document", "document.rating_rationale")
    assert rating.severity == "major" and rating.category is C.DOCUMENT_INTEGRITY
    assert by_code(found, "missing_document", "document.rhp").severity == "critical"


def test_placeholder_where_a_value_is_due(profile):
    holder = rec("issue.price_band_high", None, placeholder=True, status=FieldStatus.MISSING)
    facts = FactSet([doc("RHP-1", DocType.RHP, ("issue.price_band_high", holder))])
    e = by_code(build(profile, facts), "placeholder", "issue.price_band_high")
    assert e.severity == "critical" and "placeholder" in e.title


def test_a_stated_not_applicable_is_not_a_finding(profile):
    na = rec("issue.employee_discount", None, status=FieldStatus.NOT_APPLICABLE)
    facts = FactSet([doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.employee_discount", na))])
    assert not [e for e in build(profile, facts) if e.subject == "issue.employee_discount"]


def test_table_fields_count_through_their_columns(profile):
    rows = [("rhp.peers.pe#Peer A", rec("rhp.peers.pe", D(30)))]
    found = build(profile, FactSet([doc("RHP-1", DocType.RHP, *rows)]))
    assert not [e for e in found if e.subject == "rhp.peers"]
    assert by_code(build(profile, FactSet([doc("RHP-1", DocType.RHP, ("rhp.ofs_shares", rec("rhp.ofs_shares", D(1))))])),
                   "missing_field", "rhp.peers")


def test_a_missing_input_only_a_person_can_give_is_listed_once_with_what_waits_for_it(profile):
    found = build(profile, demo_facts(), r=ReviewerInputs())
    e = by_code(found, "reviewer_entry", "reviewer.application_amount")
    assert e.severity == "major" and "figure(s) wait for it" in e.detail
    assert by_code(found, "reviewer_entry", "reviewer.days_blocked").severity == "minor"


# ------------------------------------------------------------------------------- 2 conflicts, entries


def test_conflict_lists_every_source_and_the_hierarchys_proposal(profile):
    e = by_code(build(profile, LOT_CONFLICT), "sources_disagree", "issue.lot_size")
    assert e.category is C.CONFLICT and e.severity == "critical"  # the lot size is a critical field
    assert [(o.ref, o.value, o.rank, o.proposed) for o in e.options] == [
        ("RHP-1:issue.lot_size", "75", 1, True), ("NSE-1:issue.lot_size", "70", 2, False)]
    assert e.proposed == "RHP-1:issue.lot_size" and "red herring prospectus" in e.detail.lower()
    assert e.status is St.OPEN and e.blocks_approval


def test_selecting_a_source_resolves_the_conflict_and_feeds_the_facts(profile):
    found = build(profile, LOT_CONFLICT)
    e = by_code(found, "sources_disagree", "issue.lot_size")
    res = resolution(e, K.SELECTED, selected_value="NSE-1:issue.lot_size", source="exchange circular of 12 Oct",
                     rationale="The exchange's figure is later and is the one bids are accepted on.")
    resolved = apply_resolutions(found, [res])
    again = by_code(resolved, "sources_disagree", "issue.lot_size")
    assert again.status is St.RESOLVED and again.resolution.source == "exchange circular of 12 Oct"
    assert not again.blocks_approval
    selections = source_selections(resolved)
    assert selections == {"issue.lot_size": "NSE-1:issue.lot_size"}
    facts = FactSet([doc("RHP-1", DocType.RHP, ("issue.lot_size", rec("issue.lot_size", D(75)))),
                     doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.lot_size", rec("issue.lot_size", D(70))))],
                    selections=selections)
    fact = facts.get("issue.lot_size")
    assert fact.status is FactStatus.RESOLVED and fact.value == 70 and facts.conflicts == []
    assert len(fact.candidates) == 2  # nothing is forgotten
    rebuilt = build(profile, facts)
    same = by_code(rebuilt, "sources_disagree", "issue.lot_size")
    assert same.exception_id == e.exception_id and same.fingerprint == e.fingerprint  # the resolution still fits
    assert by_code(apply_resolutions(rebuilt, [res]), "sources_disagree", "issue.lot_size").status is St.RESOLVED


def test_a_selection_must_name_a_real_source_of_a_real_conflict():
    with pytest.raises(ValueError, match="is not one of its sources"):
        FactSet(LOT_CONFLICT_DOCS(), selections={"issue.lot_size": "XYZ-9:issue.lot_size"})
    with pytest.raises(ValueError, match="no conflict to resolve"):
        FactSet(LOT_CONFLICT_DOCS(), selections={"issue.tick_size": "RHP-1:issue.tick_size"})


def LOT_CONFLICT_DOCS():
    return [doc("RHP-1", DocType.RHP, ("issue.lot_size", rec("issue.lot_size", D(75)))),
            doc("NSE-1", DocType.NSE_ISSUE_INFO, ("issue.lot_size", rec("issue.lot_size", D(70))))]


def test_a_later_filing_of_the_same_rank_is_information_not_a_question(profile):
    old = DocumentFields("AD-1", DocType.PRICE_BAND_AD, {"issue.price_band_high": rec("issue.price_band_high", D(200))},
                         dated=date(2026, 10, 5))
    new = DocumentFields("AD-2", DocType.PRICE_BAND_AD, {"issue.price_band_high": rec("issue.price_band_high", D(210))},
                         dated=date(2026, 10, 9))
    e = by_code(build(profile, FactSet([old, new])), "superseded", "issue.price_band_high")
    assert e.severity == "info" and "supersedes" in e.detail


def test_entries_that_contradict_the_offer_terms(profile):
    x = demo_inputs()  # band 190-200, lot 75, QIB maximum bid taken from the fixture
    found = build(profile, demo_facts(), x=x, r=ReviewerInputs(application_amount=10 * CR, bid_price=D(250)))
    assert by_code(found, "bid_outside_band").severity == "critical"
    tiny = build(profile, demo_facts(), x=x, r=ReviewerInputs(application_amount=D(5000)))
    assert by_code(tiny, "below_one_lot").severity == "major"
    both = build(profile, demo_facts(), x=x, r=ReviewerInputs(application_amount=10 * CR, application_shares=D(75)))
    assert by_code(both, "amount_and_shares_differ").severity == "major"
    huge = build(profile, demo_facts(), x=x, r=ReviewerInputs(application_amount=D(10) ** 12))
    assert by_code(huge, "above_max_bid").severity == "critical"
    assert not [e for e in build(profile, demo_facts(), x=x) if e.code in
                ("bid_outside_band", "below_one_lot", "amount_and_shares_differ", "above_max_bid")]


def test_documents_describing_another_board_than_the_rulebook_block_the_run(profile):
    found = build(profile, demo_facts(), x=demo_inputs(board="sme"))
    e = by_code(found, "wrong_board")
    assert e.category is C.DOCUMENT_INTEGRITY and e.severity == "critical" and "sme issue" in e.detail
    assert not [e for e in build(profile, demo_facts(), x=demo_inputs(board="mainboard")) if e.code == "wrong_board"]


# ----------------------------------------------------------------------------------- 3 stale data


def test_market_snapshots_age_against_the_profile(profile):
    def snapshot(days: float) -> SnapshotRecord:
        return SnapshotRecord(source_url="https://example.org/gmp", retrieved_at=NOW - timedelta(days=days),
                              entered_by="Analyst")
    fresh = build(profile, demo_facts(), market_snapshots={"gmp": snapshot(0.5)}, r=ReviewerInputs(gmp=D(10)))
    assert not [e for e in fresh if e.category is C.STALE_DATA and e.code == "market_snapshot"]
    assert by_code(build(profile, demo_facts(), market_snapshots={"gmp": snapshot(3)}), "market_snapshot").severity == "minor"
    assert by_code(build(profile, demo_facts(), market_snapshots={"gmp": snapshot(9)}), "market_snapshot").severity == "major"


def test_a_market_value_entered_without_its_time_is_flagged(profile):
    e = by_code(build(profile, demo_facts(), r=ReviewerInputs(application_amount=10 * CR, gmp=D(495))), "undated_entry")
    assert e.severity == "minor" and "source and time" in e.title


def test_bank_parameters_must_be_dated_and_current(profile):
    assert by_code(build(profile, demo_facts(), bank_params_age_days=120), "bank_parameters").severity == "major"
    assert "120 days old" in by_code(build(profile, demo_facts(), bank_params_age_days=120), "bank_parameters").title
    assert by_code(build(profile, demo_facts(), bank_params_age_days=None), "bank_parameters").severity == "major"
    assert not [e for e in build(profile, demo_facts(), bank_params_age_days=95) if e.code == "bank_parameters"]


# ------------------------------------------------------------------- 4 calculations, 6 reconciliation


def test_a_loss_makes_a_multiple_not_meaningful_and_says_so(profile):
    periodic = dict(demo_inputs().periodic)
    periodic["rhp.pat"] = {k: q(D(-5) * CR) for k in periodic["rhp.pat"]}
    found = build(profile, demo_facts(), x=demo_inputs(periodic=periodic))
    nm = [e for e in found if e.code == "not_meaningful"]
    assert nm and all(e.severity == "info" and e.category is C.UNSUPPORTED_CALC for e in nm)


def test_assumed_inputs_are_listed_once_as_information(profile):
    e = by_code(build(profile, demo_facts()), "assumed_inputs")
    assert e.severity == "info" and "template-parity basis" in e.detail


def test_failed_and_unrunnable_checks_are_reconciliation_findings(profile):
    failed = CheckRecord(check_id="check.pe", description="P/E equals price over EPS", expected=D("25"), actual=D("26.4"),
                         difference=D("1.4"), tolerance=D("0.05"), passed=False, severity="major", refs=("rhp.peers.pe",))
    skipped = CheckRecord(check_id="check.nav", description="NAV equals net worth over shares", expected=None, actual=None,
                          difference=None, tolerance=D("0.05"), passed=None)
    calc = CalcResult(board="mainboard", metrics={}, checks={"check.pe": failed, "check.nav": skipped}, fingerprint="x")
    found = build(profile, demo_facts(), calc=calc)
    e = by_code(found, "check_failed")
    assert e.category is C.RECONCILIATION and e.severity == "major" and "difference 1.4" in e.detail
    assert by_code(found, "check_not_run").severity == "info"


# ------------------------------------------------------------------------------------- 5 policy


def test_policy_findings_follow_the_rules_status(profile):
    res = evaluate_policy_demo(profile, ctx=adopting({"MB-RATING": "bank_facilities"}))
    found = build(profile, demo_facts(), compliance=res)
    breach = by_code(found, "breach", "MB-MCAP")
    assert breach.severity == "critical" and breach.category is C.POLICY and "deviation" in breach.detail
    cond = by_code(found, "condition", "MB-HOLDING")
    assert cond.severity == "major" and "QIB subscription of at least" in cond.detail
    manual = by_code(found, "manual_review", "MB-LEGAL")
    assert manual.status is St.OPEN and manual.severity == "major"
    assert any(e.code == "reading_adopted" and e.subject == "MB-RATING" and e.severity == "info" for e in found)


def test_a_blocked_policy_is_one_critical_finding_not_a_wall_of_them(profile):
    meta = profile.policy.policy.model_copy(update={"version": None, "effective_date": None})
    blocked = evaluate_policy_demo(profile, policy=profile.policy.model_copy(update={"policy": meta}))
    found = build(profile, demo_facts(), compliance=blocked)
    gate = by_code(found, "policy_gate")
    assert gate.severity == "critical" and gate.blocks_approval and "provisional picture" in gate.detail
    assert not [e for e in found if e.category is C.POLICY and e.code != "policy_gate"]


def test_a_reviewers_decision_resolves_the_manual_rule_and_a_decided_breach_stays_open(profile):
    def decision(test_id: str, status: S) -> ReviewerDecision:
        return ReviewerDecision(test_id=test_id, status=status, rationale="Read the litigation section in full.",
                                decided_by="Treasury analyst", decided_at=NOW, evidence=("RHP p.312",))
    c = PolicyContext(as_of=AS_OF, bank_params_age_days=15, decisions={"MB-LEGAL": decision("MB-LEGAL", S.COMPLIANT),
                                                                       "MB-DEFAULT": decision("MB-DEFAULT", S.BREACHED)},
                      confirmation=adopting({"MB-RATING": "bank_facilities"}).confirmation)
    found = build(profile, demo_facts(), compliance=evaluate_policy_demo(profile, ctx=c))
    legal = by_code(found, "manual_review", "MB-LEGAL")
    assert legal.status is St.RESOLVED and legal.resolution.selected_value == "Compliant"
    assert legal.resolution.source == "RHP p.312" and legal.resolution.resolved_by == "Treasury analyst"
    default = by_code(found, "breach", "MB-DEFAULT")
    assert default.status is St.OPEN and default.blocks_approval and "reviewer concluded this" in default.detail
    assert not [e for e in found if e.code == "manual_review" and e.subject == "MB-DEFAULT"]


def test_rules_the_policy_extract_does_not_state_are_listed_not_invented(profile):
    res = evaluate_policy_demo(profile, ctx=adopting({"MB-RATING": "bank_facilities"}))
    listed = [t for t in res.tests if t.status is S.NOT_SPECIFIED]
    assert listed  # the demo policy leaves some of the IC note's rules unstated
    e = by_code(build(profile, demo_facts(), compliance=res), "not_specified")
    assert e.severity == "info" and all(t.title in e.detail for t in listed)


# --------------------------------------------------------------------------- 7 document integrity


def document(doc_id: str, doc_type: DocType, **kw) -> DocumentRecord:
    base = dict(doc_id=doc_id, file_name=f"{doc_id}.pdf", relative_path=f"{doc_id}.pdf", doc_type=doc_type,
                pack_label="pack", build_class=BuildClass.PUBLIC, owner="issuer", sha256="a" * 64, size_bytes=10,
                ingested_at=NOW, needs_confirmation=False)
    return DocumentRecord(**{**base, **kw})


def test_document_findings(profile):
    docs = [document("RHP-1", DocType.RHP, pii_hits={"pan": 3}, scanned_pages=2),
            document("X-1", DocType.UNKNOWN),
            document("XL-1", DocType.REFERENCE_WORKING, hidden_sheets_skipped=2, needs_confirmation=True),
            document("RHP-2", DocType.RHP, supersedes="RHP-1")]
    found = build(profile, demo_facts(), documents=docs, extraction_problems={"RHP-1": ["rhp.pat@FY2024: unreadable"]})
    assert by_code(found, "pii_found", "RHP-1").severity == "info" and "masked" in by_code(found, "pii_found").detail
    assert by_code(found, "scanned_pages", "RHP-1").severity == "minor"
    assert by_code(found, "unknown_type", "X-1").severity == "major"
    assert by_code(found, "hidden_sheets", "XL-1").severity == "info"
    assert by_code(found, "supersedes", "RHP-2").severity == "info"
    assert by_code(found, "classes_unconfirmed").severity == "major" and "XL-1.pdf" in by_code(
        found, "classes_unconfirmed").detail
    assert by_code(found, "extractor_problem", "RHP-1").severity == "minor"


def test_only_a_draft_offer_document_is_called_out(profile):
    facts = FactSet([doc("DRHP-1", DocType.DRHP, ("issue.lot_size", rec("issue.lot_size", D(75))))])
    e = by_code(build(profile, facts), "missing_document", "document.rhp")
    assert e.severity == "critical" and "draft offer document" in e.detail


def test_low_confidence_fields_are_gathered_per_document(profile):
    facts = FactSet([doc("RHP-1", DocType.RHP, ("issue.lot_size", rec("issue.lot_size", D(75), confidence=0.55)),
                         ("issue.face_value", rec("issue.face_value", D(10), confidence=0.99)))])
    e = by_code(build(profile, facts), "low_confidence", "RHP-1.confidence")
    assert "issue.lot_size (0.55)" in e.detail and "face_value" not in e.detail


# --------------------------------------------------------------------------------------- resolving


def test_only_information_can_be_acknowledged(profile):
    found = build(profile, demo_facts())
    major = next(e for e in found if e.severity == "major")
    with pytest.raises(ExceptionError, match="only information items can be acknowledged"):
        apply_resolutions(found, [resolution(major, K.ACKNOWLEDGED)])


def test_bulk_acknowledgement_takes_info_only_and_with_one_reason(profile):
    found = build(profile, demo_facts(), documents=[document("RHP-1", DocType.RHP, pii_hits={"pan": 1})])
    resolutions = acknowledge_info(found, reason="Seen; masked in outputs.", by="Treasury analyst", at=NOW)
    assert resolutions and {r.exception_id for r in resolutions} == {e.exception_id for e in found if e.severity == "info"}
    done = apply_resolutions(found, resolutions)
    assert all(e.status is St.ACKNOWLEDGED for e in done if e.severity == "info")
    assert all(e.status is St.OPEN for e in done if e.severity != "info")
    assert acknowledge_info(done, reason="Seen again, fine.", by="Treasury analyst", at=NOW) == []


def test_a_conflict_needs_a_source_and_cannot_be_merely_accepted(profile):
    found = build(profile, LOT_CONFLICT)
    e = by_code(found, "sources_disagree")
    with pytest.raises(ExceptionError, match="select one of the sources"):
        apply_resolutions(found, [resolution(e, K.SELECTED, selected_value="75", source="my memory")])
    with pytest.raises(ExceptionError, match="must be selected, not accepted"):
        apply_resolutions(found, [resolution(e, K.ACCEPTED)])
    with pytest.raises(ValueError, match="needs the value and the source"):
        resolution(e, K.SELECTED, selected_value="NSE-1:issue.lot_size")


def test_a_resolution_needs_a_reason_and_a_clock():
    with pytest.raises(ValueError):
        Resolution(exception_id="EXC-X", fingerprint="a" * 64, kind=K.ACCEPTED, rationale="ok", resolved_by="A B",
                   resolved_at=NOW)
    with pytest.raises(ValueError, match="time zone"):
        Resolution(exception_id="EXC-X", fingerprint="a" * 64, kind=K.ACCEPTED, rationale="Looked and agreed.",
                   resolved_by="A B", resolved_at=datetime(2026, 10, 14, 12, 0))


def test_a_finding_that_changes_reopens_and_says_why(profile):
    found = build(profile, LOT_CONFLICT)
    e = by_code(found, "sources_disagree")
    res = resolution(e, K.SELECTED, selected_value="NSE-1:issue.lot_size", source="exchange circular",
                     rationale="The exchange's figure is later.")
    third = FactSet([*LOT_CONFLICT_DOCS(), DocumentFields("AD-1", DocType.PRICE_BAND_AD,
                                                           {"issue.lot_size": rec("issue.lot_size", D(80))})])
    changed = by_code(apply_resolutions(build(profile, third), [res]), "sources_disagree")
    assert changed.exception_id == e.exception_id and changed.fingerprint != e.fingerprint
    assert changed.status is St.REOPENED and changed.resolution is None and changed.blocks_approval
    assert "resolved an earlier version" in changed.note and "Treasury analyst" in changed.note


def test_unknown_findings_and_latest_resolution(profile):
    found = build(profile, demo_facts())
    ghost = Resolution(exception_id="EXC-POL-DEADBEEF", fingerprint="a" * 64, kind=K.ACCEPTED,
                       rationale="Looked and agreed.", resolved_by="A B", resolved_at=NOW)
    with pytest.raises(ExceptionError, match="no such finding"):
        apply_resolutions(found, [ghost])
    e = next(x for x in found if x.severity == "minor")
    first = resolution(e, rationale="First reading, accepted.", resolved_at=NOW)
    second = resolution(e, rationale="Second reading, accepted.", resolved_at=NOW + timedelta(hours=1))
    done = next(x for x in apply_resolutions(found, [second, first]) if x.exception_id == e.exception_id)
    assert done.resolution.rationale == "Second reading, accepted."


# ------------------------------------------------------------------------------- the whole list


def test_the_summary_counts_and_what_blocks_approval(profile):
    found = build(profile, LOT_CONFLICT)
    s = summarize(found)
    assert not s.can_approve and s.blocking and s.open == sum(1 for e in found if e.needs_attention)
    assert s.by_category["conflicting_values"] == 1 and "block approval" in s.headline
    e = by_code(found, "sources_disagree")
    settled = apply_resolutions(found, [resolution(e, K.SELECTED, selected_value="RHP-1:issue.lot_size",
                                                   source="offer document", rationale="The prospectus governs.")])
    still = [x for x in settled if x.blocks_approval]
    assert all(x.severity == "critical" for x in still) and e.exception_id not in {x.exception_id for x in still}
    accepted = apply_resolutions(settled, [resolution(x) for x in still])
    after = summarize(accepted)
    assert after.can_approve and not after.blocking  # a recorded decision on every critical finding opens the gate


def test_an_identical_run_gives_an_identical_list(profile):
    one, two = build(profile, LOT_CONFLICT), build(profile, LOT_CONFLICT)
    assert [e.model_dump() for e in one] == [e.model_dump() for e in two]
    assert summarize(one).fingerprint == summarize(two).fingerprint
    assert len({e.exception_id for e in one}) == len(one)
    order = [(["critical", "major", "minor", "info"].index(e.severity)) for e in one]
    assert order == sorted(order)  # strongest first
