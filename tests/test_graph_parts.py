"""The small pieces under the run graph: people and roles, the content store, the commands and the reviewer's entries."""

from __future__ import annotations

import dataclasses
from datetime import datetime
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from ipo_note.audit.ledger import AuditAction, Ledger, LedgerError
from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.graph.actors import ALLOWED, Actor, Role, Step, role_names
from ipo_note.graph.commands import (
    CODED,
    CompleteG1,
    DocumentAnswer,
    InputChanges,
    SetInputs,
    SnapshotEntry,
    apply_changes,
    describe_changes,
    parse_command,
    reviewer_from_json,
    reviewer_to_json,
)
from ipo_note.graph.store import ContentStore, StoreError, canonical_json, digest
from ipo_note.ingest.registry import link_versions
from ipo_note.policy.engine import PolicyError, readings_to_adopt, validate_confirmation
from ipo_note.records import IST, BuildClass, DocType, DocumentRecord, PolicyConfirmation
from ipo_note.settings import load_settings

TOKEN = "G1-0-0123456789abcdef"
SHA = "a" * 64


# ----------------------------------------------------------------------------------------------- people


def test_an_actor_is_normalised_and_its_roles_are_a_sorted_set():
    a = Actor(user_id="  Asha.Menon ", name=" Asha Menon ", roles=(Role.REVIEWER, Role.PREPARER, Role.REVIEWER))
    assert a.user_id == "asha.menon" and a.name == "Asha Menon"
    assert a.roles == (Role.PREPARER, Role.REVIEWER)
    assert a.role_label == "preparer, reviewer"


@pytest.mark.parametrize("bad", [dict(user_id="x"), dict(user_id="a b"), dict(user_id="UPPER CASE"),
                                 dict(user_id="ok.id", name="Two\nLines"), dict(user_id="ok.id", roles=())])
def test_an_actor_must_be_well_formed(bad):
    fields = {"user_id": "ok.id", "name": "Okay Person", "roles": (Role.AUDITOR,), **bad}
    with pytest.raises(ValidationError):
        Actor(**fields)


def test_every_step_names_who_may_do_it_and_an_auditor_may_do_none():
    assert {s for s in Step} == set(ALLOWED)
    auditor = Actor(user_id="auditor", name="An Auditor", roles=(Role.AUDITOR,))
    assert not any(auditor.may(s) for s in Step)
    assert role_names(Step.G0) == ("reviewer",)
    assert role_names(Step.START) == ("operator", "preparer", "reviewer")
    duo = Actor(user_id="duo", name="Both Roles", roles=(Role.CHECKER, Role.APPROVER))
    assert duo.may(Step.CHECK) and duo.may(Step.APPROVE) and not duo.may(Step.SUBMIT)


# ------------------------------------------------------------------------------------------------ store


def test_the_store_names_a_blob_by_its_content_and_keeps_one_copy(tmp_path):
    store = ContentStore(tmp_path / "store")
    one = store.put(b"hello")
    assert one == digest(b"hello") and store.put(b"hello") == one and store.has(one)
    assert store.get(one) == b"hello"
    assert len([p for p in (tmp_path / "store").rglob("*") if p.is_file()]) == 1
    assert not [p for p in (tmp_path / "store").rglob(".tmp-*")]


def test_the_same_value_gets_the_same_name_whatever_the_key_order(tmp_path):
    store = ContentStore(tmp_path)
    assert store.put_json({"b": 1, "a": [1, 2]}) == store.put_json({"a": [1, 2], "b": 1})
    assert canonical_json({"é": 1}) == '{"é":1}'.encode()
    assert store.get_json(store.put_json({"a": 1})) == {"a": 1}


def test_a_blob_that_was_changed_outside_the_program_is_refused(tmp_path):
    store = ContentStore(tmp_path)
    sha = store.put(b"original")
    (tmp_path / sha[:2] / sha).write_bytes(b"edited")
    with pytest.raises(StoreError, match="does not match its name"):
        store.get(sha)
    with pytest.raises(StoreError, match="not in the store"):
        store.get("b" * 64)


@pytest.mark.parametrize("name", ["../../etc/passwd", "short", "G" * 64, "a" * 63, "a" * 65, ""])
def test_a_name_that_is_not_a_sha256_never_becomes_a_path(tmp_path, name):
    with pytest.raises(StoreError, match="not a SHA-256"):
        ContentStore(tmp_path).get(name)


# --------------------------------------------------------------------------------------------- commands


def test_a_command_is_parsed_by_its_kind_and_unknown_things_are_refused():
    c = parse_command({"kind": "g1.complete", "token": TOKEN, "confirm": True})
    assert isinstance(c, CompleteG1) and c.note is None
    assert parse_command(c) is c  # already a command
    with pytest.raises(ValidationError):
        parse_command({"kind": "g1.complete", "token": TOKEN})  # a bare token never closes the gate
    with pytest.raises(ValidationError):
        parse_command({"kind": "g1.complete", "token": TOKEN, "confirm": False})
    with pytest.raises(ValidationError):
        parse_command({"kind": "g9.nothing", "token": TOKEN})
    with pytest.raises(ValidationError):
        parse_command({"kind": "g1.complete", "token": TOKEN, "confirm": True, "actor": "someone else"})  # no names


def test_a_command_carries_no_name_and_no_time():
    for model in (CompleteG1, SetInputs):
        assert not {"actor", "by", "at", "resolved_by", "decided_by"} & set(model.model_fields)


@pytest.mark.parametrize("kind", ["g2.check", "g2.approve"])
def test_returning_the_work_needs_the_reason(kind):
    verdict = "return"
    body = {"kind": kind, "token": TOKEN, "bundle_sha256": SHA, "verdict": verdict}
    with pytest.raises(ValidationError, match="needs the reason"):
        parse_command(body)
    with pytest.raises(ValidationError, match="needs the reason"):
        parse_command({**body, "comment": "too short"})
    assert parse_command({**body, "comment": "The valuation page is missing."}).verdict == "return"


def test_a_document_answer_says_what_it_needs():
    DocumentAnswer(doc_id="NSE-1", decision="confirm")
    DocumentAnswer(doc_id="NSE-1", decision="reclassify", doc_type=DocType.RHP, reason="It is the offer document.")
    DocumentAnswer(doc_id="NSE-1", decision="exclude", reason="Belongs to a different issue.")
    for bad in (dict(decision="reclassify", reason="It is the offer document."),
                dict(decision="reclassify", doc_type=DocType.UNKNOWN, reason="It is the offer document."),
                dict(decision="reclassify", doc_type=DocType.RHP),
                dict(decision="exclude"), dict(decision="exclude", reason="no"),
                dict(decision="confirm", doc_type=DocType.RHP)):
        with pytest.raises(ValidationError):
            DocumentAnswer(doc_id="NSE-1", **bad)


def test_a_snapshot_needs_a_web_address_and_a_time_that_says_its_zone():
    ok = SnapshotEntry(source_url="https://example.org/gmp", retrieved_at=datetime(2026, 10, 14, 10, 0, tzinfo=IST))
    assert ok.retrieved_at.utcoffset() is not None
    with pytest.raises(ValidationError):
        SnapshotEntry(source_url="ftp://example.org/gmp", retrieved_at=ok.retrieved_at)
    with pytest.raises(ValidationError):
        SnapshotEntry(source_url="https://example.org/gmp", retrieved_at=datetime(2026, 10, 14, 10, 0))


def test_entries_are_bounded_and_something_must_change():
    for bad in ({"application_amount": "-1"}, {"fd_rate_pct": "101"}, {"days_blocked": "400"}, {"bid_price": "0"},
                {"scenarios": ["0"]}):
        with pytest.raises(ValidationError):
            InputChanges(**bad)
    with pytest.raises(ValidationError, match="nothing to change"):
        parse_command({"kind": "g1.inputs", "token": TOKEN, "reason": "no change at all here"})
    sent = parse_command({"kind": "g1.inputs", "token": TOKEN, "reason": "clearing the grey-market figure",
                          "changes": {"gmp": None}})
    assert sent.changes.model_fields_set == {"gmp"}  # sending null is a change; leaving it out is not


# ------------------------------------------------------------------------------- the reviewer's entries


def test_every_reviewer_entry_survives_a_round_trip_and_none_is_forgotten():
    assert CODED == {f.name for f in dataclasses.fields(ReviewerInputs)}  # a new entry must be coded here too
    r = ReviewerInputs(
        application_amount=D("995000000"), application_shares=D("4975000"), bid_price=D("199.5"), gmp=D("12.25"),
        gmp_source="desk page", treps_rate_pct=D("6.55"), fd_rate_pct=D("7.1"), days_blocked=D(3),
        fd_placement_pct=D(40), existing_issuer_shares=D(1200), issuer_industry="Defence", issuer_group="Demo Group",
        template_net_worth=D("12500000000"), template_net_worth_source="the bank's sheet", tech_led=False,
        anchor_origin=(("alpha", "foreign"), ("beta", "domestic")), scenarios=(D(10), D("12.5")))
    assert reviewer_from_json(reviewer_to_json(r)) == r
    assert reviewer_from_json(reviewer_to_json(ReviewerInputs())) == ReviewerInputs()
    with pytest.raises(ValueError, match="unknown reviewer entries"):
        reviewer_from_json({"favourite_colour": "teal"})


def test_what_is_sent_replaces_and_what_is_left_out_stays():
    before = ReviewerInputs(gmp=D(10), issuer_industry="Defence", existing_issuer_shares=D(500),
                            anchor_origin=(("alpha", "foreign"),))
    sent = InputChanges(gmp=None, application_amount=D(1000), existing_issuer_shares=None,
                        anchor_origin=({"investor_key": "beta", "origin": "domestic"},))
    after = apply_changes(before, sent)
    assert after.gmp is None and after.application_amount == D(1000)
    assert after.issuer_industry == "Defence"  # not sent, so not touched
    assert after.existing_issuer_shares == D(0)  # cleared to the default, which is zero rather than none
    assert after.anchor_origin == (("alpha", "foreign"), ("beta", "domestic"))  # merged by investor
    again = apply_changes(after, InputChanges(anchor_origin=({"investor_key": "alpha", "origin": "domestic"},)))
    assert dict(again.anchor_origin) == {"alpha": "domestic", "beta": "domestic"}
    assert apply_changes(after, InputChanges(scenarios=())).scenarios == ReviewerInputs().scenarios


def test_the_trail_gets_old_and_new_for_exactly_what_changed():
    before = ReviewerInputs(gmp=D(10))
    after = apply_changes(before, InputChanges(gmp=None, application_amount=D(1000)))
    assert describe_changes(before, after) == {"application_amount": "empty -> 1000", "gmp": "10 -> empty"}
    assert describe_changes(before, before) == {}


# ----------------------------------------------------------------------- policy confirmation, registry


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


def confirmation(profile, **kw):
    fields = dict(version="DEMO-2026.1", source_sha256=profile.policy_checksum, confirmed_by="asha",
                  confirmed_at=datetime(2026, 10, 14, tzinfo=IST), readings={})
    return PolicyConfirmation(**{**fields, **kw})


def test_a_confirmation_is_checked_when_it_is_given(profile):
    validate_confirmation(profile.policy, confirmation(profile))
    choice = readings_to_adopt(profile.policy)[0]
    validate_confirmation(profile.policy, confirmation(profile, readings={choice.test_id: choice.proposed}))
    with pytest.raises(PolicyError, match="not one of its readings"):
        validate_confirmation(profile.policy, confirmation(profile, readings={choice.test_id: "no such reading"}))
    with pytest.raises(PolicyError, match="not a rule with alternative readings"):
        validate_confirmation(profile.policy, confirmation(profile, readings={"MB-NOPE": "x"}))


def test_a_confirmation_for_another_file_than_the_one_transcribed_is_refused(profile):
    pinned = profile.policy.model_copy(update={"policy": profile.policy.policy.model_copy(update={"source_sha256": SHA})})
    validate_confirmation(pinned, confirmation(profile, source_sha256=SHA))
    with pytest.raises(PolicyError, match="not the one the rules were transcribed from"):
        validate_confirmation(pinned, confirmation(profile, source_sha256="b" * 64))


def doc(doc_id, doc_type, when):
    return DocumentRecord(doc_id=doc_id, file_name=f"{doc_id}.pdf", relative_path=f"{doc_id}.pdf", doc_type=doc_type,
                          pack_label="x", build_class=BuildClass.PUBLIC, owner="x", sha256=digest(doc_id.encode()),
                          size_bytes=1, ingested_at=datetime(2026, 1, 1, tzinfo=IST), version_or_date=when)


def test_links_between_versions_are_worked_out_afresh_each_time():
    older, newer = doc("AD-1", DocType.PRICE_BAND_AD, "2026-10-01"), doc("AD-2", DocType.PRICE_BAND_AD, "2026-10-05")
    linked = {r.doc_id: r for r in link_versions([older, newer])}
    assert linked["AD-2"].supersedes == "AD-1" and linked["AD-1"].supersedes is None
    # one of them is reclassified at G0: the link it made must not survive on the other
    as_rhp = linked["AD-1"].model_copy(update={"doc_type": DocType.RHP})
    relinked = {r.doc_id: r for r in link_versions([as_rhp, linked["AD-2"]])}
    assert relinked["AD-2"].supersedes is None and relinked["AD-1"].corroborates == ()
    same_day = {r.doc_id: r for r in link_versions([doc("AD-1", DocType.PRICE_BAND_AD, "2026-10-05"),
                                                    doc("AD-2", DocType.PRICE_BAND_AD, "2026-10-05")])}
    assert same_day["AD-1"].corroborates == ("AD-2",) and same_day["AD-1"].supersedes is None


# --------------------------------------------------------------------------------------------- the trail


def test_the_trail_names_a_run_by_its_id_and_still_takes_a_fingerprint(tmp_path):
    ledger = Ledger(tmp_path / "audit.jsonl", b"k" * 32)
    ledger.append(actor="asha", action=AuditAction.GATE_COMPLETED, subject="G0", run="RUN-20261014-3f9a2c71")
    ledger.append(actor="asha", action=AuditAction.GATE_COMPLETED, subject="G0", run="a" * 64)
    for bad in ("with space", "../x", "", "x" * 81):
        with pytest.raises((ValidationError, LedgerError)):
            ledger.append(actor="asha", action=AuditAction.GATE_COMPLETED, subject="G0", run=bad)
    assert ledger.verify().ok
    for action in ("input_entered", "gate_completed", "version_rendered", "run_failed"):
        assert AuditAction(action)
