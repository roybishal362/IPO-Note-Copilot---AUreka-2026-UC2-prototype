"""One pass of the product, from documents to findings: facts -> calculations -> policy -> exceptions.

Code finds and verifies; people decide at the gates. This module is the deterministic core that the gates, the
interface and the command line all call, so a run is the same wherever it is started:

    extract_pack     documents in a registered pack -> the fields each code parser reads from them
    assemble         fields + the reviewer's entries and decisions -> facts, metrics, policy result, exceptions,
                     and, when the pack holds the bank's own working or note, the reconciliation against them

The same inputs always give the same result and the same fingerprint (requirement R23). Nothing here calls a
model. Checked AI commentary is attached only when presenting or exporting a result.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from ipo_note.calc.engine import CalcResult, compute
from ipo_note.calc.inputs import CalcInputs, ReviewerInputs, inputs_from_facts
from ipo_note.config.loader import ProfileConfig
from ipo_note.config.models import Board
from ipo_note.policy.engine import ComplianceResult, PolicyContext, evaluate_policy
from ipo_note.reconcile.engine import ReconciliationReport, reconcile
from ipo_note.reconcile.reference import ReferenceSet
from ipo_note.llm.types import AIChecks, Narrative
from ipo_note.records import (
    BuildClass,
    DocType,
    DocumentRecord,
    ExceptionRecord,
    ExceptionSummary,
    Frozen,
    PolicyConfirmation,
    Resolution,
    ReviewerDecision,
    SnapshotRecord,
    now_ist,
)
from ipo_note.verify.exceptions import (
    ExceptionContext,
    apply_resolutions,
    build_exceptions,
    conflict_selections,
    summarize,
)
from ipo_note.verify.facts import DocumentFields, FactSet


class PipelineError(RuntimeError):
    """The run cannot proceed as asked (not a finding about the documents: those are exceptions)."""


class RunState(Frozen):
    """What people have decided so far: everything the gates record, and nothing the code can work out itself."""

    confirmation: PolicyConfirmation | None = None  # gate G0
    decisions: tuple[ReviewerDecision, ...] = ()  # rules left to a reviewer's judgement
    notes: dict[str, str] = Field(default_factory=dict)  # reviewer notes on any rule; they never change a status
    resolutions: tuple[Resolution, ...] = ()  # gate G1


@dataclass(frozen=True)
class RunRequest:
    reviewer: ReviewerInputs = field(default_factory=ReviewerInputs)
    state: RunState = field(default_factory=RunState)
    board: Board | None = None  # default: the board the documents describe
    snapshots: Mapping[str, SnapshotRecord] = field(default_factory=dict)  # market values with their retrieval time
    run_time: datetime | None = None  # the clock staleness is read from; default now


@dataclass
class RunResult:
    request: RunRequest
    board: Board
    as_of: date
    as_of_basis: str
    facts: FactSet
    inputs: CalcInputs
    calc: CalcResult
    compliance: ComplianceResult
    exceptions: list[ExceptionRecord]
    exception_summary: ExceptionSummary
    fingerprint: str  # profile, facts, calculations, policy result and findings: same inputs, same value
    reconciliation: ReconciliationReport | None = None  # against the bank's own working, note and deck, when supplied
    narrative: Narrative | None = None  # a model's summary from public facts, figures checked; not in the fingerprint
    ai_checks: AIChecks | None = None  # advisory only, also outside the fingerprint


# ------------------------------------------------------------------------------------------ extraction

Parser = Callable[..., object]


def _parsers() -> dict[DocType, Callable[..., object]]:
    from ipo_note.extract.anchor import extract_anchor_letter
    from ipo_note.extract.nse import extract_issue_information, extract_security_parameters
    from ipo_note.extract.rating import extract_rating_rationale
    from ipo_note.extract.rhp import extract_rhp

    return {  # (text index, build class, the PDF, the page cache)
        DocType.NSE_ISSUE_INFO: lambda ix, cls, pdf, cache: extract_issue_information(ix, build_class=cls),
        DocType.POST_ANCHOR_PARAMS: lambda ix, cls, pdf, cache: extract_security_parameters(ix, build_class=cls),
        DocType.ANCHOR_LETTER: lambda ix, cls, pdf, cache: extract_anchor_letter(ix, build_class=cls).result,
        DocType.RHP: lambda ix, cls, pdf, cache: extract_rhp(ix, build_class=cls, pdf_path=pdf, cache_dir=cache),
        DocType.RATING_RATIONALE: lambda ix, cls, pdf, cache: extract_rating_rationale(ix, build_class=cls),
    }


def extract_pack(records: Sequence[DocumentRecord], root: Path, cache_dir: Path,
                 ) -> tuple[list[DocumentFields], dict[str, list[str]]]:
    """Run the code parsers over every registered document they know; returns the fields and the problems found."""
    from ipo_note.extract.base import TextIndex
    from ipo_note.parse.pdf_text import extract_pdf_text

    parsers = _parsers()
    documents: list[DocumentFields] = []
    problems: dict[str, list[str]] = {}
    for record in records:
        parser = parsers.get(record.doc_type)
        if parser is None:
            continue
        path = root / record.relative_path
        pdf = extract_pdf_text(path, sha256=record.sha256, cache_dir=cache_dir / "pages")
        result = parser(TextIndex.build(record.doc_id, pdf), record.build_class, path, cache_dir / "pages")
        documents.append(DocumentFields(record.doc_id, record.doc_type, result.records))  # type: ignore[attr-defined]
        problems[record.doc_id] = list(result.problems)  # type: ignore[attr-defined]
    return documents, problems


# ------------------------------------------------------------------------------------------ assembling


def _as_of(facts: FactSet, run_time: datetime) -> tuple[date, str]:
    fact = facts.get("issue.open_date")
    if fact is not None and fact.usable and isinstance(fact.value, date):
        return fact.value, "issue opening date"
    return run_time.date(), "run date (the issue opening date was not found)"


def assemble(documents: Sequence[DocumentFields], profile: ProfileConfig, request: RunRequest | None = None, *,
             records: Sequence[DocumentRecord] = (), problems: Mapping[str, Sequence[str]] | None = None,
             reference: ReferenceSet | None = None) -> RunResult:
    """One run. `reference` is the bank's own working, note and exposure deck as read from the pack; they are
    reconciled when the profile has a reference map for their template (code only: they never reach a model)."""
    request = request or RunRequest()
    run_time = request.run_time or now_ist()
    state = request.state
    first = FactSet(documents)
    picks = conflict_selections(first, profile.fields, state.resolutions)  # gate G1 choices feed the facts
    facts = FactSet(documents, selections=picks) if picks else first
    x = inputs_from_facts(facts)
    board: Board | None = request.board
    if board is None and x.board in ("mainboard", "sme"):
        board = "mainboard" if x.board == "mainboard" else "sme"
    if board is None:
        raise PipelineError("the documents do not say whether this is a mainboard or an SME issue; choose the board")
    calc = compute(x, request.reviewer, policy=profile.policy, bank=profile.bank, board=board,
                   anchor_rules=profile.anchor_rules)
    as_of, basis = _as_of(facts, run_time)
    age = (as_of - profile.bank.as_of).days
    ctx = PolicyContext(as_of=as_of, as_of_basis=basis, confirmation=state.confirmation,
                        decisions={d.test_id: d for d in state.decisions}, notes=state.notes,
                        bank_params_age_days=age, bank_params_max_age_days=profile.run.staleness_days_bank_params)
    compliance = evaluate_policy(profile.policy, board, calc, x, request.reviewer, facts, profile.bank, ctx)
    report: ReconciliationReport | None = None
    if profile.reference is not None and reference is not None and not reference.empty:
        report = reconcile(profile.reference, reference, facts=facts, calc=calc, bank=profile.bank,
                           policy=profile.policy, board=board, lot=x.lot_size.value,
                           map_sha256=profile.files["reference"].sha256)
    found = build_exceptions(
        facts, profile.fields, calc, x, request.reviewer, compliance,
        ExceptionContext(board=board, as_of=run_time, market_snapshots=request.snapshots,
                         market_max_age_days=profile.run.staleness_days_market_inputs, bank_params_age_days=age,
                         bank_params_max_age_days=profile.run.staleness_days_bank_params, documents=tuple(records),
                         extraction_problems=problems or {}, reconciliation=report))
    exceptions = apply_resolutions(found, state.resolutions)
    summary = summarize(exceptions)
    parts: list[object] = [profile.fingerprint, calc.fingerprint, compliance.summary.fingerprint, summary.fingerprint,
                           sorted((k, f.status.value, str(f.value)) for k, f in facts.facts.items())]
    if report is not None:
        parts.append(report.fingerprint)
    fingerprint = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
    return RunResult(request, board, as_of, basis, facts, x, calc, compliance, exceptions, summary, fingerprint,
                     report)


# --------------------------------------------------------------------------------------------- outputs


def write_outputs(result: RunResult, folder: Path) -> list[Path]:
    """The run's machine-readable record. The caller has checked that the folder may hold this profile's data."""
    folder.mkdir(parents=True, exist_ok=True)
    c = result.compliance
    files: dict[str, Any] = {
        "run.json": {"fingerprint": result.fingerprint, "board": result.board, "as_of": result.as_of.isoformat(),
                     "as_of_basis": result.as_of_basis,
                     "exceptions": result.exception_summary.model_dump(mode="json"),
                     "compliance": c.summary.model_dump(mode="json")},
        "exceptions.json": [e.model_dump(mode="json") for e in result.exceptions],
        "compliance.json": [t.model_dump(mode="json") for t in c.tests],
        "metrics.json": [m.model_dump(mode="json") for m in result.calc.metrics.values()],
        "checks.json": [k.model_dump(mode="json") for k in result.calc.checks.values()],
    }
    if result.ai_checks is not None:
        files["ai_checks.json"] = result.ai_checks.model_dump(mode="json")
        if reader := result.ai_checks.second_reader:
            files["metrics.json"].append({
                "metric_id": "ai.second_reader.agree", "name": "Fields confirmed by two readers",
                "basis": "common", "value": str(reader.count("agree")), "unit": "count",
                "formula": "Count of checked agreements in ai_checks.json", "inputs": [], "status": "ok",
                "note": "Advisory count only. Excluded from the calculation engine."})
    if result.reconciliation is not None:
        recon = result.reconciliation
        files["run.json"]["reconciliation"] = {"headline": recon.headline, "by_kind": recon.by_kind,
                                               "fingerprint": recon.fingerprint}
        files["reconciliation.json"] = recon.model_dump(mode="json")
    written = []
    for name, payload in files.items():
        path = folder / name
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        written.append(path)
    return written


def public_only(records: Sequence[DocumentRecord]) -> list[DocumentRecord]:
    """The documents a model may see (public class only); everything else stays with code on this machine."""
    return [r for r in records if r.build_class is BuildClass.PUBLIC]
