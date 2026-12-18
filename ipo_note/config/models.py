"""Configuration models. A profile is four YAML files: run, policy, bank_params and (optionally) fields.

Every model forbids unknown keys, so a typo in a YAML file fails at load time instead of being ignored.
Amounts in YAML are stated in a named unit and held here in rupees as Decimal.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal, Union

from pydantic import Field, field_validator, model_validator

from ipo_note.parse.numbers import Unit
from ipo_note.records import BuildClass, Frozen
from ipo_note.settings import LLMMode, Profile

Pct = Annotated[Decimal, Field(ge=0, le=100)]
Positive = Annotated[Decimal, Field(gt=0)]
NonNegative = Annotated[Decimal, Field(ge=0)]
RuleId = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$", max_length=40)]

# Classes that may never reach a model, whatever a configuration file says.
NEVER_TO_MODEL = frozenset({BuildClass.RESTRICTED, BuildClass.GOVERNANCE, BuildClass.UNKNOWN})


class ConfigError(ValueError):
    """A configuration file is missing, malformed or unsafe."""


# --------------------------------------------------------------------------------------------- run.yaml


class ModelRole(str, Enum):
    DOC_CLASSIFIER = "doc_classifier"
    FIELD_AGENT = "field_agent"
    VISION_READER = "vision_reader"
    VISION_VERIFIER = "vision_verifier"
    ANCHOR_CLASSIFIER = "anchor_classifier"
    NARRATOR = "narrator"
    RISK_BRIEF = "risk_brief"
    SECOND_READER = "second_reader"


class ClassApproval(Frozen):
    """Written approval to send a non-public class to a model role (none exists today)."""

    build_class: BuildClass
    approved_by: str = Field(min_length=3)
    approved_on: date
    reference: str = Field(min_length=3, description="Approval e-mail or ticket reference")


class RoleConfig(Frozen):
    model_id: str | None = Field(default=None, description="Bedrock model or inference profile id; empty disables the role")
    fallback_model_ids: tuple[str, ...] = ()
    allowed_classes: tuple[BuildClass, ...] = (BuildClass.PUBLIC,)
    approvals: tuple[ClassApproval, ...] = ()
    max_tokens: int = Field(default=1024, ge=16, le=8192)
    temperature: Decimal = Field(default=Decimal(0), ge=0, le=1)
    max_calls_per_run: int = Field(default=40, ge=0, le=500)
    max_tool_calls_per_field: int = Field(default=8, ge=1, le=20)
    max_retries_per_field: int = Field(default=2, ge=0, le=5)

    @model_validator(mode="after")
    def _classes_are_safe(self) -> RoleConfig:
        forbidden = NEVER_TO_MODEL.intersection(self.allowed_classes)
        if forbidden:
            names = ", ".join(sorted(c.value for c in forbidden))
            raise ValueError(f"classes {names} can never be sent to a model")
        approved = {a.build_class for a in self.approvals}
        for cls in self.allowed_classes:
            if cls is not BuildClass.PUBLIC and cls not in approved:
                raise ValueError(f"class '{cls.value}' needs a written approval entry before a model may see it")
        return self


class ModelPrice(Frozen):
    input_per_million_usd: NonNegative
    output_per_million_usd: NonNegative
    source: str = Field(min_length=3, description="Where the price was read, and when")


class BudgetConfig(Frozen):
    max_calls_per_run: int = Field(ge=0, le=1000)
    max_input_tokens_per_run: int = Field(ge=0)
    max_output_tokens_per_run: int = Field(ge=0)
    daily_usd_cap: NonNegative
    hard_stop_usd: NonNegative
    prices: dict[str, ModelPrice] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _caps_are_ordered(self) -> BudgetConfig:
        if self.daily_usd_cap > self.hard_stop_usd:
            raise ValueError("daily_usd_cap cannot exceed hard_stop_usd")
        return self


class TracingConfig(Frozen):
    langsmith: bool = False
    hide_inputs: bool = True
    hide_outputs: bool = True
    project: str | None = None


class LLMConfig(Frozen):
    mode: LLMMode = LLMMode.OFF
    provider: Literal["bedrock", "groq"] = "bedrock"
    region: str = Field(default="ap-south-1", pattern=r"^[a-z]{2}-[a-z]+-\d$")
    roles: dict[ModelRole, RoleConfig] = Field(default_factory=dict)


class RunConfig(Frozen):
    profile: Profile
    llm: LLMConfig = LLMConfig()
    budget: BudgetConfig
    cache_model_responses: bool = True
    tracing: TracingConfig = TracingConfig()
    staleness_days_market_inputs: int = Field(default=1, ge=0, le=30)
    staleness_days_bank_params: int = Field(default=95, ge=1, le=400)

    @model_validator(mode="after")
    def _tracing_rules(self) -> RunConfig:
        if self.tracing.langsmith and self.profile is Profile.BANK:
            raise ValueError("tracing is never enabled for the bank profile")
        if self.tracing.langsmith and not (self.tracing.hide_inputs and self.tracing.hide_outputs):
            raise ValueError("tracing requires hide_inputs and hide_outputs")
        return self

    def role(self, role: ModelRole) -> RoleConfig | None:
        config = self.llm.roles.get(role)
        return config if config is not None and config.model_id else None


# ------------------------------------------------------------------------------------- bank_params.yaml


class Holding(Frozen):
    name: str = Field(min_length=2)
    industry: str | None = None
    group: str | None = None
    amount: NonNegative
    kind: Literal["equity_ipo", "equity_listed", "equity_unlisted", "other_capital_market"] = "equity_ipo"
    board: Literal["mainboard", "sme"] = "mainboard"


class ExposureSnapshot(Frozen):
    as_of: date
    mainboard_ipo_outstanding: NonNegative = Field(description="Mainboard IPO investments outstanding (internal total limit)")
    sme_ipo_outstanding: NonNegative = Field(default=Decimal(0), description="SME IPO investments outstanding (SME limit)")
    direct_capital_market: NonNegative = Field(description="Regulatory 20% measure (direct investment)")
    capital_market_all_forms: NonNegative = Field(description="Regulatory 40% measure (all forms)")
    holdings: tuple[Holding, ...] = ()


class BankParams(Frozen):
    """Authorised inputs from treasury. Amounts are entered in `unit` and converted to rupees on load."""

    synthetic: bool
    as_of: date
    owner: str = Field(min_length=3)
    source: str = Field(min_length=3)
    unit: Unit = Unit.CRORE
    net_worth: Positive
    paid_up_capital_and_reserves: Positive
    capital_funds: Positive
    bank_paid_up_capital: Positive | None = None
    exposure: ExposureSnapshot
    relationships: tuple[str, ...] = Field(default=(), description="Mock list of entities the bank has dealings with")

    @model_validator(mode="before")
    @classmethod
    def _to_rupees(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        unit = Unit(data.get("unit", Unit.CRORE))
        out = dict(data)
        for key in ("net_worth", "paid_up_capital_and_reserves", "capital_funds", "bank_paid_up_capital"):
            if out.get(key) is not None:
                out[key] = _scaled(out[key], unit, key)
        exposure = out.get("exposure")
        if isinstance(exposure, dict):
            exposure = dict(exposure)
            for key in ("mainboard_ipo_outstanding", "sme_ipo_outstanding", "direct_capital_market",
                        "capital_market_all_forms"):
                if exposure.get(key) is not None:
                    exposure[key] = _scaled(exposure[key], unit, f"exposure.{key}")
            holdings = []
            for holding in exposure.get("holdings") or ():
                if isinstance(holding, dict) and holding.get("amount") is not None:
                    holding = {**holding, "amount": _scaled(holding["amount"], unit, "holding.amount")}
                holdings.append(holding)
            exposure["holdings"] = holdings
            out["exposure"] = exposure
        return out

    @model_validator(mode="after")
    def _consistency(self) -> BankParams:
        if self.exposure.as_of > self.as_of:
            raise ValueError("exposure as_of is later than the parameters' as_of date")
        # Itemised holdings may be a subset of the totals, never more than them.
        for board, total in (("mainboard", self.exposure.mainboard_ipo_outstanding),
                             ("sme", self.exposure.sme_ipo_outstanding)):
            held = sum((h.amount for h in self.exposure.holdings if h.kind == "equity_ipo" and h.board == board), Decimal(0))
            if held > total:
                raise ValueError(f"{board} IPO holdings add up to more than the stated {board} IPO outstanding")
        return self


def _scaled(value: object, unit: Unit, key: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise ValueError(f"{key}: expected a number, got {type(value).__name__}")
    try:
        amount = Decimal(str(value).replace(",", ""))
    except Exception as exc:  # noqa: BLE001 - re-raised as a clear message
        raise ValueError(f"{key}: not a number: {value!r}") from exc
    if not amount.is_finite():
        raise ValueError(f"{key}: not a finite number")
    return amount * unit.multiplier


# ------------------------------------------------------------------------------------------ policy.yaml

Board = Literal["mainboard", "sme"]
# "investee_or_bank_capital": Banking Regulation Act s.19(2), the lower of the investee's paid-up share capital
# and the bank's own paid-up share capital and reserves.
LimitBase = Literal["net_worth", "paid_up_capital_and_reserves", "capital_funds", "investee_or_bank_capital"]
LimitMeasure = Literal[
    "single_issue_application",
    "mainboard_ipo_total",
    "sme_ipo_total",
    "direct_capital_market",
    "capital_market_all_forms",
    "investee_holding_face_value",
    "single_borrower",
    "group_borrower",
]


class _Test(Frozen):
    id: RuleId
    title: str = Field(min_length=3)
    clause: str = Field(min_length=3, description="Policy wording as transcribed")
    section: str | None = Field(default=None, description="Policy section the clause sits in")
    page: int | None = Field(default=None, ge=1)
    severity: Literal["critical", "major", "minor"] = "major"


# Readings of a rule's wording. The FIRST one listed is the bank's established reading (its working and IC
# note); the others are evaluated too, and the test is marked sensitive when one of them gives a worse result.


class RatingTest(_Test):
    kind: Literal["rating_min"]
    min_rating: str = Field(pattern=r"^(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|C[+-]?|D)$")
    outlooks: tuple[Literal["stable", "positive", "negative", "developing"], ...] = ("stable",)
    definitions: tuple[Literal["bank_facilities", "issuer"], ...] = Field(default=("bank_facilities", "issuer"),
                                                                           min_length=1)
    max_age_days: int = Field(default=365, ge=30, le=1000, description="Older ratings go to manual review")

    @field_validator("definitions")
    @classmethod
    def _unique_readings(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique(value)


class MetricMinTest(_Test):
    kind: Literal["metric_min"]
    metric: Literal["post_issue_market_cap"]
    min_value: Positive
    unit: Unit = Unit.CRORE
    evaluate_at: tuple[Literal["floor", "cap"], ...] = ("floor", "cap")


class ProfitYearsTest(_Test):
    kind: Literal["profit_years"]
    years: int = Field(ge=1, le=10)
    tech_led_years: int | None = Field(default=None, ge=1, le=10)


class FreeFloatTest(_Test):
    kind: Literal["free_float_min"]
    min_pct: Pct
    # template: offer ÷ pre-issue shares (the working); offer_post: offer ÷ post-issue shares (the IC note's label);
    # tradable: shares not locked in at listing ÷ post-issue shares (the policy's words); public_holding: non-promoter.
    definitions: tuple[Literal["template", "offer_post", "tradable", "public_holding"], ...] = Field(
        default=("template", "offer_post", "tradable", "public_holding"), min_length=1)

    @field_validator("definitions")
    @classmethod
    def _unique_readings(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique(value)


class HoldingTest(_Test):
    kind: Literal["holding_max_pct"]
    max_pct: Pct
    strict: bool = True


class AllotmentCapTest(_Test):
    kind: Literal["allotment_max_amount"]
    max_amount: Positive
    unit: Unit = Unit.CRORE
    scope: Literal["industry_or_group", "industry", "group", "issue"] = "industry_or_group"
    # alone: this allotment against the cap (the working); with_existing: plus holdings in the same industry or group
    definitions: tuple[Literal["alone", "with_existing"], ...] = Field(default=("alone", "with_existing"), min_length=1)

    @field_validator("definitions")
    @classmethod
    def _unique_readings(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique(value)


class TrackRecordTest(_Test):
    kind: Literal["track_record_min_years"]
    years: int = Field(ge=1, le=50)


class ExchangeTest(_Test):
    kind: Literal["listed_exchange"]
    exchanges: tuple[str, ...] = Field(min_length=1)


class SastTest(_Test):
    kind: Literal["sast"]
    disclosure_pct: Pct
    open_offer_pct: Pct
    # disclosure: no SAST obligation at all (Regulation 29 disclosure); open_offer: no open-offer obligation
    definitions: tuple[Literal["disclosure", "open_offer"], ...] = Field(default=("disclosure", "open_offer"),
                                                                       min_length=1)

    @model_validator(mode="after")
    def _ordered(self) -> SastTest:
        if self.disclosure_pct >= self.open_offer_pct:
            raise ValueError("the disclosure point must be below the open-offer trigger")
        _unique(self.definitions)
        return self


class StopLossTest(_Test):
    kind: Literal["stop_loss"]
    pct: Pct


class LimitTest(_Test):
    kind: Literal["limit"]
    limit_ids: tuple[RuleId, ...] = Field(min_length=1)


class ManualTest(_Test):
    kind: Literal["manual_review"]
    evidence: tuple[str, ...] = ()
    attestation: bool = Field(default=False, description="Needs a dated reviewer attestation")


class FinancialSectorTest(_Test):
    """A rule that applies only when the issuer is a bank or other financial institution (cross-holding rules)."""

    kind: Literal["financial_sector_only"]
    limit: str | None = Field(default=None, description="The limit as stated, shown when the rule applies")


def _unique(values: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(values)) != len(values):
        raise ValueError("a reading is listed twice")
    return values


PolicyTest = Annotated[
    Union[
        RatingTest,
        MetricMinTest,
        ProfitYearsTest,
        FreeFloatTest,
        HoldingTest,
        AllotmentCapTest,
        TrackRecordTest,
        ExchangeTest,
        SastTest,
        StopLossTest,
        LimitTest,
        ManualTest,
        FinancialSectorTest,
    ],
    Field(discriminator="kind"),
]


class LimitRule(Frozen):
    id: RuleId
    name: str = Field(min_length=3)
    category: Literal["internal", "regulatory"]
    base: LimitBase
    pct: Pct
    measure: LimitMeasure
    applies_to: tuple[Board, ...] = ("mainboard", "sme")
    binding: bool = Field(default=True, description="False: shown with a manual-review flag (for example credit limits)")
    clause: str = Field(min_length=3)
    section: str | None = None
    page: int | None = Field(default=None, ge=1)


class ApprovalRoute(Frozen):
    """Who recommends and who approves an investment, and who may approve it with deviations."""

    committee: str = Field(min_length=3)
    members: tuple[str, ...] = ()
    approver: str = Field(min_length=2)
    in_absence: str | None = None
    deviations: str = Field(min_length=3, description="Who may approve an investment that breaches a rule")
    clause: str = Field(min_length=3)
    section: str | None = None
    page: int | None = Field(default=None, ge=1)


class PolicyMeta(Frozen):
    name: str = Field(min_length=3)
    synthetic: bool
    version: str | None = None
    effective_date: date | None = None
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    transcribed_by: str = Field(min_length=2)
    transcribed_on: date
    not_specified: tuple[str, ...] = Field(default=(), description="Rules the policy does not state (never invented)")


class PolicyConfig(Frozen):
    policy: PolicyMeta
    boards: dict[Board, tuple[PolicyTest, ...]]
    limits: tuple[LimitRule, ...]
    approval: dict[Board, ApprovalRoute] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _references(self) -> PolicyConfig:
        limit_ids = [limit.id for limit in self.limits]
        if len(set(limit_ids)) != len(limit_ids):
            raise ValueError("duplicate limit ids")
        known = set(limit_ids)
        seen: set[str] = set()
        for board, tests in self.boards.items():
            for test in tests:
                key = f"{board}:{test.id}"
                if key in seen:
                    raise ValueError(f"duplicate test id {test.id} in {board}")
                seen.add(key)
                if isinstance(test, LimitTest):
                    missing = [i for i in test.limit_ids if i not in known]
                    if missing:
                        raise ValueError(f"{test.id} refers to unknown limits: {', '.join(missing)}")
                    wrong_board = [i for i in test.limit_ids if board not in next(l for l in self.limits if l.id == i).applies_to]
                    if wrong_board:
                        raise ValueError(f"{test.id}: limits {', '.join(wrong_board)} do not apply to {board}")
        return self

    def tests_for(self, board: Board) -> tuple[PolicyTest, ...]:
        return self.boards.get(board, ())

    def limits_for(self, board: Board) -> tuple[LimitRule, ...]:
        return tuple(limit for limit in self.limits if board in limit.applies_to)


# ------------------------------------------------------------------------------------------ fields.yaml


class FieldSpec(Frozen):
    id: str = Field(pattern=r"^[a-z][a-z0-9_.]*$")
    name: str
    type: Literal["decimal", "integer", "text", "date", "bool", "table"]
    unit_kind: Literal["money", "shares", "percent", "multiple", "per_share", "count", "none"] = "none"
    period: Literal["none", "fiscal_year", "stub", "as_of"] = "none"
    source_docs: tuple[str, ...] = ()
    expected_section: str | None = None
    synonyms: tuple[str, ...] = ()
    mandatory: bool = False
    critical: bool = False
    build_class: BuildClass = BuildClass.PUBLIC

    @field_validator("critical")
    @classmethod
    def _critical_is_mandatory(cls, value: bool, info) -> bool:  # type: ignore[no-untyped-def]
        if value and not info.data.get("mandatory", False):
            raise ValueError("a critical field must also be mandatory")
        return value


class FieldCatalogue(Frozen):
    fields: tuple[FieldSpec, ...]

    def spec_for(self, field_id: str) -> FieldSpec | None:
        """The spec of a field id; a column of a table field ('rhp.peers.pe') resolves to its table ('rhp.peers')."""
        by_id = {spec.id: spec for spec in self.fields}
        if field_id in by_id:
            return by_id[field_id]
        parent = by_id.get(field_id.rsplit(".", 1)[0])
        return parent if parent is not None and parent.type == "table" else None

    @model_validator(mode="after")
    def _unique(self) -> FieldCatalogue:
        ids = [f.id for f in self.fields]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate field ids: {', '.join(dupes)}")
        return self

    def get(self, field_id: str) -> FieldSpec:
        for spec in self.fields:
            if spec.id == field_id:
                return spec
        raise KeyError(field_id)


# ---------------------------------------------------------------------------------------- anchor_origin.yaml


class AnchorRules(Frozen):
    """Name rules for anchor investors the allocation letter does not classify (see anchor_origin.yaml).

    Every entry is upper case without punctuation, because names are compared in that form: an entry written any other
    way would silently never match."""

    foreign_forms: tuple[str, ...] = ()
    foreign_places: tuple[str, ...] = ()
    foreign_institutions: tuple[str, ...] = ()
    aif_phrases: tuple[str, ...] = ()
    domestic_institutions: tuple[str, ...] = ()

    @field_validator("*")
    @classmethod
    def _plain_upper_case(cls, entries: tuple[str, ...]) -> tuple[str, ...]:
        for entry in entries:
            if not re.fullmatch(r"[A-Z0-9]+(?: [A-Z0-9]+)*", entry):
                raise ValueError(f"{entry!r}: write it in upper case, with single spaces and no punctuation")
        if len(set(entries)) != len(entries):
            raise ValueError("an entry is listed twice")
        return entries
