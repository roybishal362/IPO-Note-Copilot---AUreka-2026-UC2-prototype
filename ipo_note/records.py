"""Output-schema records (Data Document section 9; build brief section 5.2).

Every record is immutable once written. A correction creates a new version that points to the old one,
so nothing a reviewer saw is ever silently overwritten.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer, field_validator, model_validator

IST = timezone(timedelta(hours=5, minutes=30), name="IST")


def now_ist() -> datetime:
    return datetime.now(IST)


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DocType(str, Enum):
    RHP = "rhp"
    DRHP = "drhp"
    PROSPECTUS = "prospectus"
    NSE_ISSUE_INFO = "nse_issue_information"
    POST_ANCHOR_PARAMS = "nse_post_anchor_parameters"
    ANCHOR_LETTER = "anchor_allocation_letter"
    PRICE_BAND_AD = "price_band_advertisement"
    RATING_RATIONALE = "rating_rationale"
    MARKET_LINKS = "market_data_links"
    INVESTMENT_POLICY = "investment_policy"
    EXPOSURE_REPORT = "capital_market_exposure"
    REFERENCE_WORKING = "reference_working"
    REFERENCE_NOTE = "reference_ic_note"
    GOVERNANCE = "governance"
    UNKNOWN = "unknown"


class BuildClass(str, Enum):
    """How the product may use a document. Anything not PUBLIC stays on the machine."""

    PUBLIC = "public"  # may reach the approved model provider
    LICENSED = "licensed"  # third-party licensed content: local code only, cite, never redistribute
    INTERNAL = "internal"  # bank internal: local code only
    RESTRICTED = "restricted"  # answer keys and reference outputs: local only, never in public artefacts
    GOVERNANCE = "governance"  # requirement documents: local only
    UNKNOWN = "unknown"  # treated as RESTRICTED until a reviewer confirms it at gate G0

    @property
    def model_allowed(self) -> bool:
        return self is BuildClass.PUBLIC


class Citation(Frozen):
    document_id: str
    pdf_page: int | None = Field(default=None, ge=1)
    printed_page: str | None = None
    quote: str | None = Field(default=None, max_length=400)
    bbox: tuple[float, float, float, float] | None = None
    locator: str | None = None  # sheet!cell, slide number, or table/row reference for non-PDF sources


class DocumentRecord(Frozen):
    """File metadata required by Data Document section 3."""

    doc_id: str
    file_name: str
    relative_path: str
    doc_type: DocType
    pack_label: str
    build_class: BuildClass
    owner: str
    version_or_date: str | None = None
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size_bytes: int = Field(ge=0)
    ingested_at: datetime
    page_count: int | None = None
    text_chars: int | None = None
    scanned_pages: int = 0
    supersedes: str | None = None
    corroborates: tuple[str, ...] = ()
    pii_hits: dict[str, int] = Field(default_factory=dict)
    hidden_sheets_skipped: int = 0
    classification_basis: tuple[str, ...] = ()
    needs_confirmation: bool = True
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None

    @field_validator("ingested_at", "confirmed_at")
    @classmethod
    def _tz_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("timestamps must be timezone-aware")
        return value


class SnapshotRecord(Frozen):
    """A changeable public value (GMP, subscription) with its retrieval time (PS section 9)."""

    source_url: str
    retrieved_at: datetime
    sha256: str | None = None
    entered_by: str
    caveat: str = "Indicative market data; not relied on for compliance."

    def staleness_days(self, at: datetime | None = None) -> float:
        reference = at or now_ist()
        return (reference - self.retrieved_at).total_seconds() / 86400


class ExtractionMethod(str, Enum):
    TABLE = "table"
    TEXT = "text"
    AGENT = "agent"
    VISION = "vision"
    ANCHOR = "anchor"
    MANUAL = "manual"
    REFERENCE = "reference"


class FieldStatus(str, Enum):
    VERIFIED = "verified"
    PENDING = "pending"
    MISSING = "missing"
    NOT_APPLICABLE = "not_applicable"  # the source itself prints NA or a dash: a stated absence, not a reading gap
    CONFLICT = "conflict"
    OVERRIDDEN = "overridden"


FieldValue = Decimal | str | date | bool | None


def _tag_value(value: object) -> object:
    """JSON form of a value that keeps its type: Decimals and dates would otherwise come back as strings."""
    if isinstance(value, Decimal):
        return {"$decimal": format(value, "f")}
    if isinstance(value, date):
        return {"$date": value.isoformat()}
    return value


def _untag_value(value: object) -> object:
    if isinstance(value, dict) and len(value) == 1:
        if "$decimal" in value:
            return Decimal(value["$decimal"])
        if "$date" in value:
            return date.fromisoformat(value["$date"])
    return value


# A field value that survives a JSON round trip with its type (Decimal, date, bool, text or None).
TypedValue = Annotated[FieldValue, BeforeValidator(_untag_value), PlainSerializer(_tag_value, when_used="json")]


class ExtractedFieldRecord(Frozen):
    field_id: str
    name: str
    value: TypedValue
    unit: str | None = None
    currency: str | None = None
    period: str | None = None
    citation: Citation | None = None
    row_label: str | None = None
    column_header: str | None = None
    method: ExtractionMethod
    evidence_confidence: float = Field(ge=0.0, le=1.0)
    placeholder_flag: bool = False
    status: FieldStatus = FieldStatus.PENDING
    build_class: BuildClass
    note: str | None = None
    version: int = Field(default=1, ge=1)
    previous_version: str | None = None

    @property
    def is_missing(self) -> bool:
        """Missing is never zero: a placeholder or an absent value stays missing (PS section 9)."""
        return self.value is None or self.placeholder_flag


# ------------------------------------------------------------------------------------- calculated metrics


class Basis(str, Enum):
    """Which definition a metric follows. Both are kept so that every difference can be explained."""

    TEMPLATE = "template"  # the bank's working, formula reproduced exactly (including its known quirks)
    STANDARD = "standard"  # the Data Document definition (section 4 and 6)
    COMMON = "common"  # both bases use the same formula


class MetricStatus(str, Enum):
    OK = "ok"
    NOT_MEANINGFUL = "not_meaningful"  # for example P/E on a loss: shown as "NM", never as a negative multiple
    NOT_COMPUTED = "not_computed"  # an input is missing, a placeholder, or stated as not applicable
    INVALID = "invalid"  # division by zero, a negative denominator or non-comparable periods (Data Document 6)


class MetricInput(Frozen):
    """One input of a calculation and where it came from (Data Document 6: formula, inputs and lineage)."""

    name: str
    ref: str = Field(description="field record key, 'bank.<param>', 'reviewer.<input>', 'constant.<name>' or 'metric:<id>'")
    value: TypedValue
    unit: str | None = None
    assumed: bool = Field(default=False, description="a default or assumption, not a sourced value")


class CalculatedMetricRecord(Frozen):
    metric_id: str
    name: str
    basis: Basis
    value: Decimal | None
    unit: str
    period: str | None = None
    formula: str
    inputs: tuple[MetricInput, ...] = ()
    status: MetricStatus = MetricStatus.OK
    note: str | None = None
    excel: str | None = Field(default=None, description="the formula as an Excel template; {0}, {1} are the inputs")
    exception_ids: tuple[str, ...] = ()
    parity_status: str = Field(default="not_checked", pattern=r"^(not_checked|match|mismatch)$")

    @property
    def usable(self) -> bool:
        return self.status is MetricStatus.OK and self.value is not None


class CheckRecord(Frozen):
    """An identity or cross-document check: two ways of getting one number that must agree."""

    check_id: str
    description: str
    expected: Decimal | None
    actual: Decimal | None
    difference: Decimal | None
    tolerance: Decimal
    passed: bool | None = Field(description="None when an input is missing, so the check could not run")
    severity: str = Field(default="major", pattern=r"^(critical|major|minor|info)$")
    refs: tuple[str, ...] = ()
    note: str | None = None
    unit: str | None = None  # of expected, actual and difference (money is in rupees)


# ------------------------------------------------------------------------------------------ compliance


class ComplianceStatus(str, Enum):
    """The bank's four test statuses (Data Document 4.5) and four states around them.

    BLOCKED: the policy version is not confirmed at gate G0, so no automated conclusion is given.
    NOT_APPLICABLE: the rule applies only to another kind of issuer (for example banks and financial institutions).
    MONITORING: a rule that applies after listing (stop-loss); recorded, nothing to test before investing.
    NOT_SPECIFIED: the policy does not state this rule; nothing is assumed in its place.
    """

    COMPLIANT = "compliant"
    CONDITIONAL = "conditional"
    MANUAL_REVIEW = "manual_review"
    BREACHED = "breached"
    BLOCKED = "blocked"
    NOT_APPLICABLE = "not_applicable"
    MONITORING = "monitoring"
    NOT_SPECIFIED = "not_specified"

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self]

    @property
    def rank(self) -> int:
        """Higher is worse. Used to combine readings and to find the worst result of a run."""
        return _STATUS_RANK[self]


_STATUS_LABELS = {
    ComplianceStatus.COMPLIANT: "Compliant",
    ComplianceStatus.CONDITIONAL: "Conditional",
    ComplianceStatus.MANUAL_REVIEW: "Manual review",
    ComplianceStatus.BREACHED: "Breached",
    ComplianceStatus.BLOCKED: "Blocked",
    ComplianceStatus.NOT_APPLICABLE: "Not applicable",
    ComplianceStatus.MONITORING: "Applies after listing",
    ComplianceStatus.NOT_SPECIFIED: "Not in the policy",
}
_STATUS_RANK = {
    ComplianceStatus.NOT_SPECIFIED: 0,
    ComplianceStatus.NOT_APPLICABLE: 0,
    ComplianceStatus.MONITORING: 0,
    ComplianceStatus.COMPLIANT: 1,
    ComplianceStatus.CONDITIONAL: 2,
    ComplianceStatus.MANUAL_REVIEW: 3,
    ComplianceStatus.BREACHED: 4,
    ComplianceStatus.BLOCKED: 5,
}


class Reading(Frozen):
    """The result of a rule under one reading of its wording (definition sensitivity) or one price point."""

    definition: str
    label: str
    actual: str | None = None
    value: Decimal | None = None
    status: ComplianceStatus
    note: str | None = None
    primary: bool = False


class ReviewerDecision(Frozen):
    """A person's conclusion on a rule the engine leaves to manual review. Automated results are never overridden."""

    test_id: str = Field(min_length=3)
    status: ComplianceStatus
    rationale: str = Field(min_length=10)
    decided_by: str = Field(min_length=2, description="Role, and name where the bank's process records it")
    decided_at: datetime
    evidence: tuple[str, ...] = ()

    @field_validator("status")
    @classmethod
    def _conclusive(cls, value: ComplianceStatus) -> ComplianceStatus:
        if value not in (ComplianceStatus.COMPLIANT, ComplianceStatus.BREACHED, ComplianceStatus.NOT_APPLICABLE):
            raise ValueError("a reviewer decision concludes compliant, breached or not applicable")
        return value

    @field_validator("decided_at")
    @classmethod
    def _zoned(cls, value: datetime) -> datetime:
        return _require_zone(value)


def _require_zone(value: datetime) -> datetime:
    """Audit times must say which clock they were read from."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("the time must carry a time zone (for example +05:30)")
    return value


class PolicyConfirmation(Frozen):
    """Gate G0: a reviewer confirms which policy version the transcribed rules come from."""

    version: str = Field(min_length=1)
    effective_date: date | None = None
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed_by: str = Field(min_length=2)
    confirmed_at: datetime
    note: str | None = None
    # The bank's reading of each rule whose wording admits more than one (test id → reading), adopted at G0.
    readings: dict[str, str] = Field(default_factory=dict)

    @field_validator("confirmed_at")
    @classmethod
    def _zoned(cls, value: datetime) -> datetime:
        return _require_zone(value)


class ComplianceTestRecord(Frozen):
    test_id: str
    title: str
    kind: str
    clause: str
    section: str | None = None
    page: int | None = None
    threshold: str
    actual: str | None = None
    status: ComplianceStatus  # effective status, after gate G0 and any reviewer decision
    computed: ComplianceStatus  # what the engine concluded on its own
    readings: tuple[Reading, ...] = ()
    sensitive: bool = False  # another reading of the wording gives a worse result
    borderline: bool = False  # within the borderline margin of the threshold
    condition: str | None = None  # what must happen for a conditional result to hold
    required_subscription: Decimal | None = None  # QIB subscription the condition needs (strictly above)
    evidence: tuple[str, ...] = ()  # metric ids and fact keys behind the result
    severity: str = Field(default="major", pattern=r"^(critical|major|minor)$")
    note: str | None = None
    blocked_reason: str | None = None
    decision: ReviewerDecision | None = None
    reviewer_note: str | None = None  # the decision's rationale, or a note a reviewer adds to any rule


class ComplianceSummary(Frozen):
    board: str
    policy_name: str
    policy_version: str | None
    outcome: str = Field(pattern=r"^(eligible|eligible_subject_to_conditions|manual_review_required|"
                                 r"not_eligible_as_proposed|blocked)$")
    provisional_outcome: str | None = None  # the outcome the engine would give once gate G0 is passed
    headline: str
    counts: dict[str, int]
    conditions: tuple[str, ...] = ()
    deviations: tuple[str, ...] = ()
    manual_reviews: tuple[str, ...] = ()
    sensitive: tuple[str, ...] = ()
    strictest_condition: str | None = None  # one subscription level that meets every subscription condition
    ceiling: str | None = None  # the largest application the limits allow, and what binds it
    approval: str | None = None
    blocked_reason: str | None = None
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")  # same inputs, same result (requirement R23)


# ------------------------------------------------------------------------------------------- exceptions


class ExceptionCategory(str, Enum):
    """The seven kinds of finding a reviewer must see (design v3 section 6)."""

    MISSING_FIELD = "missing_field"
    CONFLICT = "conflicting_values"
    STALE_DATA = "stale_data"
    UNSUPPORTED_CALC = "unsupported_calculation"
    POLICY = "policy"
    RECONCILIATION = "reconciliation"
    DOCUMENT_INTEGRITY = "document_integrity"

    @property
    def label(self) -> str:
        return {"missing_field": "Missing field", "conflicting_values": "Conflicting values",
                "stale_data": "Stale data", "unsupported_calculation": "Unsupported calculation",
                "policy": "Policy", "reconciliation": "Reconciliation difference",
                "document_integrity": "Document integrity"}[self.value]


SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "info": 3}


class ExceptionStatus(str, Enum):
    OPEN = "open"
    RESOLVED = "resolved"  # a reviewer selected a value or accepted the finding, with a rationale
    ACKNOWLEDGED = "acknowledged"  # an information item noted, alone or in bulk
    REOPENED = "reopened"  # an earlier resolution no longer applies because the finding changed


class ResolutionKind(str, Enum):
    SELECTED = "selected_value"  # a value chosen among the sources, or entered with its source
    ACCEPTED = "accepted"  # the finding was reviewed and stands (a deviation, a condition, a stated gap)
    ACKNOWLEDGED = "acknowledged"  # information only


class ExceptionOption(Frozen):
    """One candidate value for a conflict, with the source that states it."""

    ref: str
    value: str
    source: str
    rank: int
    proposed: bool = False


class Resolution(Frozen):
    """Data Document section 5: the selected value, rationale, source, reviewer and time."""

    exception_id: str
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$", description="the finding this resolution answers")
    kind: ResolutionKind
    selected_value: str | None = None
    rationale: str = Field(min_length=10)
    source: str | None = None
    resolved_by: str = Field(min_length=2)
    resolved_at: datetime

    @field_validator("resolved_at")
    @classmethod
    def _zoned(cls, value: datetime) -> datetime:
        return _require_zone(value)

    @model_validator(mode="after")
    def _complete(self) -> Resolution:
        if self.kind is ResolutionKind.SELECTED and not (self.selected_value and self.source):
            raise ValueError("a selected value needs the value and the source it comes from")
        return self


class ExceptionRecord(Frozen):
    exception_id: str
    category: ExceptionCategory
    code: str  # the specific kind within the category, for filtering
    severity: str = Field(pattern=r"^(critical|major|minor|info)$")
    title: str
    detail: str
    subject: str  # the fact, rule, metric or document it is about
    evidence: tuple[str, ...] = ()
    options: tuple[ExceptionOption, ...] = ()
    proposed: str | None = None
    status: ExceptionStatus = ExceptionStatus.OPEN
    resolution: Resolution | None = None
    note: str | None = None
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")

    @property
    def blocks_approval(self) -> bool:
        return self.severity == "critical" and self.status in (ExceptionStatus.OPEN, ExceptionStatus.REOPENED)

    @property
    def needs_attention(self) -> bool:
        return self.status in (ExceptionStatus.OPEN, ExceptionStatus.REOPENED) and self.severity != "info"


class ExceptionSummary(Frozen):
    total: int
    open: int
    by_category: dict[str, int]
    by_severity: dict[str, int]
    blocking: tuple[str, ...]  # open critical findings: the run cannot be approved while any remain
    can_approve: bool
    headline: str
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
