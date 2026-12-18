"""What a person can say at a gate, as data.

A command is an intent and nothing more. It carries no name and no time: who said it comes from the signed-in actor
and when from the server's clock, so neither can be written into a request. Every command names the prompt it
answers (`token`), so an answer to a screen that has since changed is refused instead of applied to the wrong thing.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, model_validator

from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.models import Board
from ipo_note.records import ComplianceStatus, DocType, Frozen, ResolutionKind, SnapshotRecord

HEX64 = r"^[0-9a-f]{64}$"
Rationale = Annotated[str, Field(min_length=10, max_length=2000)]
Comment = Annotated[str, Field(max_length=1000)]


class _Command(Frozen):
    kind: str
    token: str = Field(min_length=6, max_length=120, description="the prompt this answers")


# ------------------------------------------------------------------------------------------------- gate G0


class PolicyAnswer(Frozen):
    """The reviewer's statement of which policy the transcribed rules come from, and how the bank reads the rules
    whose wording admits more than one reading (test id -> reading)."""

    version: str = Field(min_length=1, max_length=80)
    effective_date: date | None = None
    source_sha256: str = Field(pattern=HEX64)
    note: str | None = Field(default=None, max_length=500)
    readings: dict[str, str] = Field(default_factory=dict)


class DocumentAnswer(Frozen):
    """What a reviewer says about one document: it is what it was classified as, it is something else, or it is not
    to be used at all."""

    doc_id: str = Field(min_length=3, max_length=120)
    decision: Literal["confirm", "reclassify", "exclude"]
    doc_type: DocType | None = None
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _complete(self) -> DocumentAnswer:
        if self.decision == "reclassify":
            if self.doc_type is None or self.doc_type is DocType.UNKNOWN:
                raise ValueError("reclassifying a document needs the type it really is")
            if not self.reason or len(self.reason) < 10:
                raise ValueError("reclassifying a document needs a reason")
        elif self.doc_type is not None:
            raise ValueError("only a reclassification names a type")
        if self.decision == "exclude" and (not self.reason or len(self.reason) < 10):
            raise ValueError("leaving a document out needs a reason")
        return self


class ConfirmG0(_Command):
    kind: Literal["g0.confirm"] = "g0.confirm"
    policy: PolicyAnswer
    bank_params_sha256: str = Field(pattern=HEX64, description="the bank parameters the reviewer was shown")
    confirm_remaining_documents: bool = Field(default=False, description="the rest are what they were classified as")
    documents: tuple[DocumentAnswer, ...] = ()


# ------------------------------------------------------------------------------------------------- gate G1


class Resolve(_Command):
    kind: Literal["g1.resolve"] = "g1.resolve"
    exception_id: str = Field(min_length=3, max_length=120)
    fingerprint: str = Field(pattern=HEX64, description="the version of the finding the reviewer was looking at")
    resolution: ResolutionKind
    selected_value: str | None = Field(default=None, max_length=500)
    source: str | None = Field(default=None, max_length=500)
    rationale: Rationale


class AcknowledgeInfo(_Command):
    """One reason for every open information item. Findings of any other severity are never swept up."""

    kind: Literal["g1.acknowledge_info"] = "g1.acknowledge_info"
    rationale: Rationale


class Decide(_Command):
    """A conclusion on a rule the engine leaves to manual review."""

    kind: Literal["g1.decide"] = "g1.decide"
    test_id: str = Field(min_length=3, max_length=120)
    status: ComplianceStatus
    rationale: Rationale
    evidence: tuple[Annotated[str, Field(max_length=300)], ...] = ()


class Note(_Command):
    """A reviewer's note on any rule. It never changes a status."""

    kind: Literal["g1.note"] = "g1.note"
    test_id: str = Field(min_length=3, max_length=120)
    note: str = Field(min_length=3, max_length=1000)


class AnchorOriginChoice(Frozen):
    investor_key: str = Field(min_length=1, max_length=200)
    origin: Literal["domestic", "foreign"]


class InputChanges(Frozen):
    """Entries only a person can make. A field that is sent changes (null clears it); a field left out stays."""

    application_amount: Decimal | None = Field(default=None, ge=0, description="rupees")
    application_shares: Decimal | None = Field(default=None, ge=0)
    bid_price: Decimal | None = Field(default=None, gt=0, description="rupees; the band's cap when empty")
    gmp: Decimal | None = Field(default=None, description="grey-market premium per share, rupees")
    gmp_source: str | None = Field(default=None, max_length=300)
    treps_rate_pct: Decimal | None = Field(default=None, ge=0, le=100)
    fd_rate_pct: Decimal | None = Field(default=None, ge=0, le=100)
    days_blocked: Decimal | None = Field(default=None, ge=0, le=365)
    fd_placement_pct: Decimal | None = Field(default=None, ge=0, le=100)
    existing_issuer_shares: Decimal | None = Field(default=None, ge=0, description="shares the bank already holds")
    issuer_industry: str | None = Field(default=None, max_length=200)
    issuer_group: str | None = Field(default=None, max_length=200)
    template_net_worth: Decimal | None = Field(default=None, gt=0)
    template_net_worth_source: str | None = Field(default=None, max_length=300)
    tech_led: bool | None = None
    anchor_origin: tuple[AnchorOriginChoice, ...] = ()
    scenarios: tuple[Annotated[Decimal, Field(gt=0, le=10000)], ...] = Field(default=(), max_length=20)


SnapshotName = Literal["gmp", "subscription"]


class SnapshotEntry(Frozen):
    """Where and when a changeable market value was read (Problem Statement section 9). Without it the value cannot
    be called current."""

    source_url: str = Field(pattern=r"^https?://[^\s]{4,480}$")
    retrieved_at: datetime

    @model_validator(mode="after")
    def _zoned(self) -> SnapshotEntry:
        if self.retrieved_at.tzinfo is None or self.retrieved_at.utcoffset() is None:
            raise ValueError("the retrieval time must carry a time zone (for example +05:30)")
        return self


class SetInputs(_Command):
    kind: Literal["g1.inputs"] = "g1.inputs"
    changes: InputChanges = InputChanges()
    board: Board | None = Field(default=None, description="chosen when the documents do not say")
    snapshots: dict[SnapshotName, SnapshotEntry] = Field(default_factory=dict)
    reason: Rationale

    @model_validator(mode="after")
    def _something(self) -> SetInputs:
        if not self.changes.model_fields_set and self.board is None and not self.snapshots:
            raise ValueError("nothing to change")
        return self


class CompleteG1(_Command):
    kind: Literal["g1.complete"] = "g1.complete"
    confirm: Literal[True]  # an explicit statement, so a bare token can never close the gate
    note: Comment | None = Field(default=None, description="why major findings stay open, when any do")


# ------------------------------------------------------------------------------------------------- gate G2


class Submit(_Command):
    kind: Literal["g2.submit"] = "g2.submit"
    bundle_sha256: str = Field(pattern=HEX64, description="the files the preparer was shown")
    verdict: Literal["submit", "return"] = "submit"  # "return": the preparer found a mistake and takes it back to G1
    comment: Comment | None = None

    @model_validator(mode="after")
    def _reason(self) -> Submit:
        if self.verdict == "return" and (not self.comment or len(self.comment.strip()) < 10):
            raise ValueError("returning the work needs the reason")
        return self


class Check(_Command):
    kind: Literal["g2.check"] = "g2.check"
    bundle_sha256: str = Field(pattern=HEX64)
    verdict: Literal["pass", "return"]
    comment: Comment | None = None

    @model_validator(mode="after")
    def _reason(self) -> Check:
        if self.verdict == "return" and (not self.comment or len(self.comment.strip()) < 10):
            raise ValueError("returning the work needs the reason")
        return self


class Approve(_Command):
    kind: Literal["g2.approve"] = "g2.approve"
    bundle_sha256: str = Field(pattern=HEX64)
    verdict: Literal["approve", "return"]
    comment: Comment | None = None

    @model_validator(mode="after")
    def _reason(self) -> Approve:
        if self.verdict == "return" and (not self.comment or len(self.comment.strip()) < 10):
            raise ValueError("returning the work needs the reason")
        return self


Command = Annotated[
    ConfirmG0 | Resolve | AcknowledgeInfo | Decide | Note | SetInputs | CompleteG1 | Submit | Check | Approve,
    Field(discriminator="kind"),
]
_ADAPTER: TypeAdapter[Any] = TypeAdapter(Command)


def parse_command(raw: Mapping[str, Any] | _Command) -> _Command:
    """A command from a request body or from Python; anything malformed raises pydantic's ValidationError."""
    if isinstance(raw, _Command):
        return raw
    parsed: _Command = _ADAPTER.validate_python(dict(raw))
    return parsed


# ----------------------------------------------------------------------------- the reviewer's entries as JSON

_DECIMAL = ("application_amount", "application_shares", "bid_price", "gmp", "treps_rate_pct", "fd_rate_pct",
            "days_blocked", "fd_placement_pct", "template_net_worth")
_TEXT = ("gmp_source", "issuer_industry", "issuer_group", "template_net_worth_source")
CODED = frozenset({*_DECIMAL, *_TEXT, "existing_issuer_shares", "tech_led", "anchor_origin", "scenarios"})


def reviewer_to_json(r: ReviewerInputs) -> dict[str, Any]:
    """Decimals travel as text so nothing passes through a binary float."""
    out: dict[str, Any] = {}
    for name in _DECIMAL:
        value = getattr(r, name)
        out[name] = None if value is None else str(value)
    for name in _TEXT:
        out[name] = getattr(r, name)
    out["existing_issuer_shares"] = str(r.existing_issuer_shares)
    out["tech_led"] = r.tech_led
    out["anchor_origin"] = [list(pair) for pair in r.anchor_origin]
    out["scenarios"] = [str(s) for s in r.scenarios]
    return out


def reviewer_from_json(raw: Mapping[str, Any]) -> ReviewerInputs:
    known = {f.name for f in dataclasses.fields(ReviewerInputs)}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"unknown reviewer entries: {', '.join(sorted(unknown))}")
    kw: dict[str, Any] = {}
    for name in _DECIMAL:
        if raw.get(name) is not None:
            kw[name] = Decimal(raw[name])
    for name in _TEXT:
        if raw.get(name) is not None:
            kw[name] = raw[name]
    if raw.get("existing_issuer_shares") is not None:
        kw["existing_issuer_shares"] = Decimal(raw["existing_issuer_shares"])
    if raw.get("tech_led") is not None:
        kw["tech_led"] = bool(raw["tech_led"])
    if raw.get("anchor_origin"):
        kw["anchor_origin"] = tuple((str(k), str(o)) for k, o in raw["anchor_origin"])
    if raw.get("scenarios"):
        kw["scenarios"] = tuple(Decimal(s) for s in raw["scenarios"])
    return ReviewerInputs(**kw)


def snapshots_to_json(snapshots: Mapping[str, SnapshotRecord]) -> dict[str, Any]:
    return {name: snap.model_dump(mode="json") for name, snap in sorted(snapshots.items())}


def snapshots_from_json(raw: Mapping[str, Any]) -> dict[str, SnapshotRecord]:
    return {name: SnapshotRecord.model_validate(item) for name, item in raw.items()}


def apply_changes(before: ReviewerInputs, changes: InputChanges) -> ReviewerInputs:
    """The entries after a reviewer's change: what was sent replaces, what was left out stays."""
    sent = changes.model_fields_set
    update: dict[str, Any] = {}
    for name in sent:
        value = getattr(changes, name)
        if name == "existing_issuer_shares":
            update[name] = Decimal(0) if value is None else value
        elif name == "anchor_origin":
            merged = dict(before.anchor_origin)
            merged.update({choice.investor_key: choice.origin for choice in changes.anchor_origin})
            update[name] = tuple(sorted(merged.items()))
        elif name == "scenarios":
            update[name] = tuple(changes.scenarios) or ReviewerInputs().scenarios
        else:
            update[name] = value
    return dataclasses.replace(before, **update)


def describe_changes(before: ReviewerInputs, after: ReviewerInputs) -> dict[str, str]:
    """Field -> 'old -> new', for the audit trail, over exactly the entries that differ."""
    old, new = reviewer_to_json(before), reviewer_to_json(after)
    return {name: f"{_shown(old[name])} -> {_shown(new[name])}" for name in sorted(old) if old[name] != new[name]}


def _shown(value: Any) -> str:
    if value is None or value == [] or value == "":
        return "empty"
    if isinstance(value, list):
        return "; ".join(", ".join(str(part) for part in item) if isinstance(item, list) else str(item)
                         for item in value)
    return str(value)
