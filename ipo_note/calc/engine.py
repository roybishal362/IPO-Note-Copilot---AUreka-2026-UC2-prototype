"""The calculation engine: facts + reviewer entries + policy + bank parameters → metrics and checks.

Deterministic: no model is involved, the order of computation is fixed and the result carries a fingerprint
that must not change between runs on the same inputs (requirement R23).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from ipo_note.calc.allotment import AllotmentRules, compute_allotment
from ipo_note.calc.anchor import AnchorBook, compute_anchor
from ipo_note.calc.checks import compute_checks
from ipo_note.calc.core import MetricBook, Q
from ipo_note.calc.financials import compute_financials
from ipo_note.calc.holding import compute_holding
from ipo_note.calc.inputs import CalcInputs, ReviewerInputs, TemplateConventions
from ipo_note.calc.issue import compute_issue
from ipo_note.calc.limits import compute_limits, industry_group_exposure
from ipo_note.calc.market import compute_market
from ipo_note.calc.valuation import compute_valuation
from ipo_note.config.models import (
    AllotmentCapTest,
    AnchorRules,
    BankParams,
    Board,
    HoldingTest,
    PolicyConfig,
    SastTest,
    StopLossTest,
)
from ipo_note.records import CalculatedMetricRecord, CheckRecord


@dataclass
class CalcResult:
    board: Board | None
    metrics: dict[str, CalculatedMetricRecord]
    checks: dict[str, CheckRecord]
    fingerprint: str
    notes: list[str] = field(default_factory=list)
    anchor: AnchorBook | None = None  # the investors behind the anchor lines, when the letter's lines were read

    def value(self, metric_id: str) -> Decimal | None:
        record = self.metrics.get(metric_id)
        return record.value if record is not None and record.usable else None

    @property
    def failed_checks(self) -> list[CheckRecord]:
        return [c for c in self.checks.values() if c.passed is False]

    @property
    def unresolved_checks(self) -> list[CheckRecord]:
        return [c for c in self.checks.values() if c.passed is None]


def _policy_q(value: Decimal, ref: str, name: str, unit: str) -> Q:
    return Q(value, ref, name, unit)


def allotment_rules(policy: PolicyConfig | None, board: Board | None, bank: BankParams | None,
                    r: ReviewerInputs) -> AllotmentRules:
    if policy is None or board is None:
        return AllotmentRules()
    rules: dict[str, object] = {}
    for test in policy.tests_for(board):
        ref = f"policy.{test.id}"
        if isinstance(test, HoldingTest):
            rules["holding_max_pct"] = _policy_q(test.max_pct, ref, "holding limit", "percent")
            rules["holding_strict"] = test.strict
        elif isinstance(test, AllotmentCapTest):
            rules["allotment_cap"] = _policy_q(test.max_amount * test.unit.multiplier, ref, "allotment cap", "rupee")
        elif isinstance(test, SastTest):
            rules["sast_disclosure_pct"] = _policy_q(test.disclosure_pct, ref, "SAST disclosure point", "percent")
            rules["open_offer_pct"] = _policy_q(test.open_offer_pct, ref, "open-offer trigger", "percent")
    if bank is not None and "allotment_cap" in rules:
        rules["existing_industry_group"] = industry_group_exposure(bank, r.issuer_industry, r.issuer_group)
    return AllotmentRules(**rules)  # type: ignore[arg-type]


def compute(
    x: CalcInputs,
    r: ReviewerInputs | None = None,
    *,
    policy: PolicyConfig | None = None,
    bank: BankParams | None = None,
    board: Board | None = None,
    conventions: TemplateConventions | None = None,
    anchor_rules: AnchorRules | None = None,
) -> CalcResult:
    r = r or ReviewerInputs()
    tc = conventions or TemplateConventions()
    board = board or (x.board if x.board in ("mainboard", "sme") else None)  # type: ignore[assignment]
    book = MetricBook()
    notes: list[str] = []

    compute_issue(book, x, tc)
    compute_valuation(book, x, r, tc)
    compute_financials(book, x)
    compute_holding(book, x)
    if anchor_rules is None and x.anchor_lines:
        from ipo_note.config.loader import default_anchor_rules

        anchor_rules = default_anchor_rules()
    anchor = compute_anchor(book, x, r, anchor_rules) if anchor_rules is not None else None
    compute_allotment(book, x, r, allotment_rules(policy, board, bank, r))
    bid = x.price_cap.renamed("bid price (cap of the band)") if r.bid_price is None else Q(
        r.bid_price, "reviewer.bid_price", "bid price", "rupee_per_share")
    if bank is not None and policy is not None and board is not None:
        compute_limits(book, x, bank, policy.limits_for(board), x.company, bid)
    else:
        notes.append("limits not computed: " + ", ".join(
            name for name, value in (("bank parameters", bank), ("policy", policy), ("board", board)) if value is None)
            + " not available")
    stop = None
    if policy is not None and board is not None:
        stop = next((Q(t.pct, f"policy.{t.id}", "stop-loss percentage", "percent")
                     for t in policy.tests_for(board) if isinstance(t, StopLossTest)), None)
    compute_market(book, r, tc, bid, stop)
    compute_checks(book, x)
    return CalcResult(board=board, metrics=book.metrics, checks=book.checks, fingerprint=book.fingerprint(), notes=notes,
                      anchor=anchor)
