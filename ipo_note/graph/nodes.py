"""The graph's steps. Each does one thing and saves a small record of it.

Steps that read or write things (ingest, extract, assemble, render) never ask a person anything. The three gates
only wait for an answer and take it. Nothing a person decided is applied before `gates.plan` has accepted it, and a
gate never raises on an answer: a refusal that slips past the engine's own check is recorded and the gate asks again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from langgraph.types import interrupt

from ipo_note.audit.ledger import AuditAction
from ipo_note.config.models import ModelRole
from ipo_note.graph import gates
from ipo_note.graph.actors import Actor
from ipo_note.graph.runtime import Runtime, fields_to_json
from ipo_note.graph.state import Event, RunValues, stamp
from ipo_note.llm import reader, risks
from ipo_note.llm.checks import checked_call, enabled
from ipo_note.llm.narrate import figures, public_facts
from ipo_note.llm.types import AIChecks, RiskBrief
from ipo_note.pipeline import PipelineError, RunResult
from ipo_note.render.note import AuditStamp


class RenderError(RuntimeError):
    """The files cannot go to a committee: the workbook's formulas do not agree with the engine's numbers."""


Node = Callable[[RunValues], dict[str, Any]]
_ITER = {"G0": "g0_iter", "G1": "g1_iter", "G2": "g2_iter"}


def _at(rt: Runtime) -> str:
    return rt.clock().isoformat(timespec="seconds")


def make_nodes(rt: Runtime) -> dict[str, Node]:
    def ingest(state: RunValues) -> dict[str, Any]:
        run_id = state["run_id"]
        folder = rt.run_dir(run_id)
        folder.mkdir(parents=True, exist_ok=True)
        records = rt.stages.ingest(Path(state["pack_root"]), rt.settings.cache_root, folder)
        flagged = [r for r in records if r.needs_confirmation and r.confirmed_by is None]
        events = [Event(AuditAction.RUN_CREATED, run_id, "operator", {
            "profile": state["profile"], "pack": Path(state["pack_root"]).name, "documents": len(records),
            "policy_checksum": rt.profile.policy_checksum[:16], "profile_fingerprint": rt.profile.fingerprint[:16]},
            "created")]
        events += [Event(AuditAction.DOCUMENT_INGESTED, r.doc_id, "system", {
            "file_name": r.file_name, "doc_type": r.doc_type.value, "build_class": r.build_class.value,
            "sha256": r.sha256, "bytes": r.size_bytes, "pages": r.page_count, "scanned_pages": r.scanned_pages,
            "pii_kinds": ", ".join(sorted(r.pii_hits)) or None, "hidden_sheets_skipped": r.hidden_sheets_skipped},
            f"ingested:{r.doc_id}") for r in records]
        rt.record(run_id, state["started_by"], events, token="ingest")
        return {"registry_sha": rt.put_registry(records), "timeline": [stamp(
            "ingest", _at(rt), f"{len(records)} document(s) registered; {len(flagged)} await a decision at gate G0")]}

    def extract(state: RunValues) -> dict[str, Any]:
        records = rt.records(state)
        documents, problems = rt.stages.extract(records, Path(state["pack_root"]), rt.settings.cache_root)
        fields = sum(len(d.records) for d in documents)
        found = sum(len(p) for p in problems.values())
        return {"fields_sha": rt.store.put_json(fields_to_json(documents)), "problems_sha": rt.store.put_json(problems),
                "timeline": [stamp("extract", _at(rt), f"{fields} field(s) read from {len(documents)} document(s) by "
                                                        f"code; {found} parser problem(s) noted")]}

    def fill(state: RunValues) -> dict[str, Any]:
        return {"timeline": [stamp("fill", _at(rt), "Every field used in the working was read by "
                                                    "code, and fields code could not find are listed as missing")]}

    def assemble(state: RunValues) -> dict[str, Any]:
        run_time = _at(rt)
        values: dict[str, Any] = {**state, "run_time": run_time}
        try:
            result = rt.result(values)
        except PipelineError as exc:
            return {"run_time": run_time, "blocked": str(exc), "g1_done": False, "fingerprint": None,
                    "timeline": [stamp("assemble", run_time, f"Cannot be worked out yet: {exc}")]}
        s = result.exception_summary
        return {"run_time": run_time, "blocked": None, "fingerprint": result.fingerprint, "g1_done": False,
                "label": result.inputs.company or state.get("label"),
                "timeline": [stamp("assemble", run_time,
                                   f"Worked out: {result.compliance.summary.headline}. {s.headline}")]}

    def record_check(state: RunValues, detail: dict[str, object]) -> None:
        if detail:
            role = str(detail["role"])
            version = int(state.get("version", 0)) + 1
            event = Event(AuditAction.MODEL_CALL, role, "system", {**detail, "version": version}, role)
            rt.record(state["run_id"], "system", [event], token=f"{role}-{version}")

    def second_read(state: RunValues) -> dict[str, Any]:
        """Check the public pages once before review. Reuse an unchanged reviewed version on return."""
        if not rt.settings.ai_second_reader or not enabled(rt.settings, rt.profile) or state.get("blocked"):
            return {}
        result = rt.result(state)
        previous = state.get("ai_checks")
        if previous and previous["fingerprint"] == result.fingerprint and previous.get("second_reader"):
            return {}
        try:
            pages = reader.cited_pages(result, rt.records(state), Path(state["pack_root"]))
        except Exception as exc:  # the PDF may have changed or gone away since extraction
            return {"ai_checks": None, "timeline": [
                stamp("second_read", _at(rt), f"Page check skipped ({type(exc).__name__})")]}
        report, detail = checked_call(
            settings=rt.settings, profile=rt.profile, spend_file=rt.root / "spend.jsonl", run_id=state["run_id"],
            role=ModelRole.SECOND_READER, system=reader.SYSTEM, inputs=reader.page_inputs(pages), key="fields",
            cap=3000, schema=reader.SCHEMA, schema_name="issue_terms",
            validate=lambda rows: reader.check_fields(rows, result, pages))
        if report is not None:
            detail.update(agree=report.count("agree"), differs=report.count("differs"),
                          proposed=report.count("proposed"), dropped=len(report.dropped))
        record_check(state, detail)
        if report is None:
            return {"ai_checks": None} if previous else {}
        checks = AIChecks(fingerprint=result.fingerprint, second_reader=report)
        summary = (f"AI cross-check of public pages. {report.count('agree')} agree, {report.count('differs')} "
                   f"differ, {report.count('proposed')} proposed, {len(report.dropped)} dropped. "
                   "Only the original readings enter the working.")
        return {"ai_checks": checks.model_dump(mode="json"), "timeline": [stamp("second_read", _at(rt), summary)]}

    def risk_brief(state: RunValues, result: RunResult) -> RiskBrief | None:
        if not rt.settings.ai_risks or not enabled(rt.settings, rt.profile):
            return None
        previous = state.get("ai_checks")
        if previous and previous["fingerprint"] == result.fingerprint and previous.get("risks"):
            return RiskBrief.model_validate(previous["risks"])
        inputs, evidence = risks.risk_inputs(result)
        allowed = set().union(*(figures(i.text) for i in public_facts(result)))
        brief, detail = checked_call(
            settings=rt.settings, profile=rt.profile, spend_file=rt.root / "spend.jsonl", run_id=state["run_id"],
            role=ModelRole.RISK_BRIEF, system=risks.SYSTEM, inputs=inputs, key="bullets", cap=1500,
            schema=risks.SCHEMA, schema_name="risk_brief",
            validate=lambda rows: risks.check_risks(rows, evidence, allowed))
        if brief is not None:
            detail.update(accepted=len(brief.bullets), dropped=len(brief.dropped))
        record_check(state, detail)
        return brief

    def narrate(state: RunValues) -> dict[str, Any]:
        """Draft the summary first, then the optional risk brief from cited facts."""
        run_id = state["run_id"]
        result = rt.result(state)
        outcome = rt.narrate(result, run_id, state.get("narrative"))
        if outcome.called:
            at = _at(rt)
            status = "failed" if outcome.reason == "the answer was empty" else outcome.status
            rt.record(run_id, "system", [Event(AuditAction.MODEL_CALL, "narrator", "system", {
                "role": "narrator", "model_id": outcome.model_id, "status": status, "reason": outcome.reason,
                "reasoning_tokens": outcome.reasoning_tokens,
                "input_tokens": outcome.input_tokens, "output_tokens": outcome.output_tokens,
                "figures_checked": outcome.narrative.figures_checked if outcome.narrative else 0,
                "unsupported_figures": ", ".join(outcome.unsupported)}, f"narrate:{at}")], token=f"narrate-{at}")
        narrative = asdict(outcome.narrative) if outcome.narrative is not None else None
        update: dict[str, Any] = {"narrative": narrative, "timeline": [stamp("narrate", _at(rt), outcome.timeline())]}
        brief = risk_brief(state, result)
        previous = state.get("ai_checks")
        report = None
        if previous and rt.settings.ai_second_reader and enabled(rt.settings, rt.profile):
            report = reader.current_report(result, AIChecks.model_validate(previous).second_reader)
        if brief or report:
            checks = AIChecks(fingerprint=result.fingerprint, risks=brief, second_reader=report)
            update["ai_checks"] = checks.model_dump(mode="json")
        elif previous:
            update["ai_checks"] = None
        return update

    def render(state: RunValues) -> dict[str, Any]:
        run_id = state["run_id"]
        version = int(state.get("version", 0)) + 1
        result = rt.with_narrative(rt.result(state), state)
        trail = rt.ledger_report()  # the head the note prints: every decision that shaped this version is in it
        stamp_ = AuditStamp(trail.entries, trail.head, trail.ok, None if trail.ok else trail.describe())
        out = rt.stages.render(result, rt.version_dir(run_id, version), rt.office, stamp_)
        if out.parity_failures:
            raise RenderError("; ".join(out.parity_failures))
        bundle = rt.make_bundle(version, out.files, result, stamp_)
        events = [Event(AuditAction.VERSION_RENDERED, f"bundle-v{version}", "system", {
            "version": version, "bundle_sha256": bundle["sha256"], "run_fingerprint": result.fingerprint[:16],
            "files": len(out.files), "formula_cells": out.formula_cells, "open_findings": bundle["open_findings"],
            "open_critical": bundle["open_critical"], "policy_outcome": bundle["policy_outcome"]},
            f"version:{version}:{bundle['sha256'][:12]}")]
        events += [Event(AuditAction.OUTPUT_EXPORTED, entry["name"], "system", {
            "sha256": entry["sha256"], "bytes": entry["bytes"], "version": version},
            f"export:{version}:{entry['name']}:{entry['sha256'][:12]}") for entry in bundle["files"]]
        rt.record(run_id, "system", events, token=f"render-{version}")
        rendered = {"version": version, "sha256": bundle["sha256"], "manifest": rt.store.put_json(bundle)}
        kept = [b for b in state.get("bundles") or [] if int(b["version"]) != version]
        return {"version": version, "bundle": bundle, "bundles": [*kept, rendered], "signoff": {}, "g2_iter": 0,
                "rejection": None,
                "timeline": [stamp("render", _at(rt), f"Version {version}: {len(out.files)} file(s) written; "
                                                      f"{bundle['headline']}")]}

    def gate(name: str) -> Node:
        def run(state: RunValues) -> dict[str, Any]:
            waiting = gates.prompt(state, name, rt)
            answer = interrupt(waiting)
            return answered(state, name, waiting, answer)

        return run

    def answered(state: Mapping[str, Any], name: str, waiting: Mapping[str, Any], answer: Mapping[str, Any]
                 ) -> dict[str, Any]:
        """Take an answer the engine has already checked. If it is refused now all the same, record that and ask again."""
        actor = Actor.model_validate(answer["actor"])
        now = datetime.fromisoformat(answer["at"])
        try:
            plan = gates.plan(state, waiting, answer["command"], actor, now, rt)
        except gates.CommandRejected as exc:
            return {_ITER[name]: int(state.get(_ITER[name], 0)) + 1,  # type: ignore[misc]
                    "rejection": {"message": str(exc), "by": actor.user_id, "at": now.isoformat(timespec="seconds")}}
        rt.record(state["run_id"], actor.user_id, plan.events, token=str(waiting["token"]))  # type: ignore[arg-type]
        update = dict(plan.update)
        update["timeline"] = [gates.timeline_for(plan, actor, name, now)]
        return update

    return {"ingest": ingest, "g0": gate("G0"), "extract": extract, "fill": fill, "assemble": assemble,
            "second_read": second_read, "g1": gate("G1"), "narrate": narrate, "render": render, "g2": gate("G2")}


# ------------------------------------------------------------------------------------------------ the routes


def route_g0(state: RunValues) -> str:
    return "extract" if (state.get("run_state") or {}).get("confirmation") else "g0"


def route_g1(state: RunValues) -> str:
    return "narrate" if state.get("g1_done") else "g1"


def route_g2(state: RunValues) -> str:
    if state.get("approved"):
        return "end"
    return "assemble" if not state.get("g1_done") else "g2"
