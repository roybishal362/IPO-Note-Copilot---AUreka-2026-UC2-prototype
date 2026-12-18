"""What the screens read about a run besides the gate it waits at.

* the working: every fact with the document, page and line it was read from (and any source that disagrees), every
  calculation with its formula and inputs, the identity checks, the anchor book;
* the policy tests, with the outcome, the limits and the allotment scenarios;
* the note as the committee will read it: the very blocks the Word file is built from, and the sources of its [n]
  markers;
* the documents of the run, and where a quote sits on a page (for the highlight on the page image).

All of it is derived from the run's result, which the engine works out from what its store holds and what people
decided (Runtime.result): reading it changes nothing and needs no gate. Numbers go out as text so that no digit is
lost on the way (a decimal is never a float here); dates are ISO. The screen formats them.
"""

from __future__ import annotations

import re
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from ipo_note.config.loader import ProfileConfig
from ipo_note.parse.pdf_text import find_text_boxes
from ipo_note.pipeline import RunResult
from ipo_note.records import DocumentRecord
from ipo_note.render.note import AuditStamp, note_content
from ipo_note.verify.facts import Candidate, Fact, concept_of

# Where a fact belongs on the working screen, by the start of its key (the catalogue's own section wins).
GROUPS = (("issue.", "Issue terms"), ("category.", "Category split"), ("anchor.", "Anchor allocation"),
          ("rule.", "Exchange rules"), ("rhp.", "Offer document"), ("rating.", "Credit rating"))
# A field that is a column of a table ('rhp.peers.pe') is named by its table and its column ("Peers: P/E").
TABLES = {"rhp.peers": "Peers", "rhp.litigation": "Litigation"}
COLUMNS = {"revenue": "Revenue", "face_value": "Face value", "price": "Closing price", "pe": "P/E",
           "eps_basic": "Basic EPS", "eps_diluted": "Diluted EPS", "ronw": "RoNW", "nav": "NAV per share",
           "criminal": "Criminal proceedings", "tax": "Tax proceedings", "regulatory": "Statutory or regulatory actions",
           "disciplinary": "Disciplinary actions", "material_civil": "Material civil litigation",
           "amount": "Aggregate amount involved"}
# The note's cell shades, as the tones the screen uses.
TONES = {"DFF0D8": "ok", "FFF2CC": "warn", "F4CCCC": "bad", "FCE5CD": "review", "EEEEEE": "info"}


def plain(value: Any) -> Any:
    """A value as JSON can carry it without loss: decimals and dates as text, enums by value."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [plain(v) for v in value]
    return value


# ------------------------------------------------------------------------------------------- the working


def _source(c: Candidate) -> dict[str, Any]:
    record, cite = c.record, c.record.citation
    return {"doc_id": c.doc_id, "doc_type": c.doc_type.value, "value": plain(record.value), "unit": record.unit,
            "page": cite.pdf_page if cite else None, "printed_page": cite.printed_page if cite else None,
            "quote": cite.quote if cite else None, "locator": cite.locator if cite else None,
            "method": record.method.value, "confidence": record.evidence_confidence,
            "placeholder": record.placeholder_flag, "note": record.note}


def _split(key: str) -> tuple[str, str | None, str | None]:
    """'rhp.revenue@FY2026' -> (field, period, None); 'rhp.strengths#2' -> (field, None, '2')."""
    head, _, row = key.partition("#")
    field, _, period = head.partition("@")
    return field, period or None, row or None


def fact_json(key: str, fact: Fact, profile: ProfileConfig) -> dict[str, Any]:
    field, period, row = _split(key)
    if fact.chosen is not None:
        field = fact.chosen.record.field_id
    spec = profile.fields.spec_for(field)
    group = next((label for prefix, label in GROUPS if field.startswith(prefix)), "Other")
    name = spec.name if spec else (fact.chosen.record.name if fact.chosen else field)
    if spec is not None and spec.type == "table" and field != spec.id:
        column = field.removeprefix(spec.id + ".")
        name = f"{TABLES.get(spec.id, spec.name)}: {COLUMNS.get(column, column.replace('_', ' '))}"
    chosen = fact.chosen
    return {
        "key": key, "field_id": field, "name": name, "group": group,
        "section": spec.expected_section if spec else None, "type": spec.type if spec else None,
        "unit_kind": spec.unit_kind if spec else None, "period": period, "row": row,
        "value": plain(fact.value), "unit": fact.unit, "status": fact.status.value, "usable": fact.usable,
        "note": fact.note, "mandatory": bool(spec and spec.mandatory), "critical": bool(spec and spec.critical),
        "source": _source(chosen) if chosen is not None else None,
        "others": [_source(c) for c in fact.candidates if c is not chosen],
        "disagreeing": [c.doc_id for c in fact.disagreeing],
    }


def _anchor(result: RunResult) -> dict[str, Any] | None:
    book = result.calc.anchor
    if book is None:
        return None
    total = book.total_shares
    investors = []
    for inv in book.investors:
        investors.append({
            "rank": inv.rank, "key": inv.key, "label": inv.label, "category": inv.category, "origin": inv.origin,
            "basis": inv.basis, "shares": plain(inv.shares), "complete": inv.complete,
            "share_pct": plain(round(inv.shares * 100 / total, 2)) if total else None,
            "decided_by_reviewer": inv.decided_by_reviewer,
            "lines": [{"serial": line.serial, "name": line.name, "letter_category": line.letter_category,
                       "shares": plain(line.shares.value), "ref": line.shares.ref} for line in inv.lines]})
    by_origin = {o: plain(sum((i.shares for i in book.with_origin(o)), Decimal(0))) for o in
                 ("domestic", "foreign", "unclassified")}
    return {"total_shares": plain(total), "investors": investors, "by_origin": by_origin}


def working(result: RunResult, profile: ProfileConfig) -> dict[str, Any]:
    facts = [fact_json(k, f, profile) for k, f in sorted(result.facts.facts.items())]
    return {
        "fingerprint": result.fingerprint, "board": result.board, "as_of": plain(result.as_of),
        "as_of_basis": result.as_of_basis, "company": result.inputs.company,
        "facts": facts,
        "metrics": [m.model_dump(mode="json") for m in result.calc.metrics.values()],
        "checks": [c.model_dump(mode="json") for c in result.calc.checks.values()],
        "anchor": _anchor(result),
        "notes": list(result.calc.notes),
    }


# ------------------------------------------------------------------------------------------- the policy


def compliance(result: RunResult) -> dict[str, Any]:
    c = result.compliance
    scenarios = [m.model_dump(mode="json") for k, m in sorted(result.calc.metrics.items())
                 if k.startswith(("allotment.", "holding.", "limits."))]
    return {"fingerprint": result.fingerprint, "board": result.board, "as_of": plain(result.as_of),
            "summary": c.summary.model_dump(mode="json"),
            "tests": [t.model_dump(mode="json") for t in c.tests],
            "metrics": scenarios,
            "reviewer": plain(asdict(result.request.reviewer)),
            # the reviewer's own notes, apart from decisions (a test's reviewer_note joins the two)
            "notes": dict(result.request.state.notes)}


# ------------------------------------------------------------------------------------------- the note

_MARK = re.compile(r"\[(\d{1,4})\]")


def note(result: RunResult, trail: AuditStamp | None, *, issued_version: int | None) -> dict[str, Any]:
    content = note_content(result, trail=trail)
    sources = []
    for s in content.sources:
        fact = result.facts.get(concept_of(s.key))
        chosen = fact.chosen if fact is not None else None
        sources.append({"number": s.number, "key": s.key, "where": s.where,
                        "source": _source(chosen) if chosen is not None else None})
    blocks = []
    for block in content.blocks:
        out = dict(block)
        fills = block.get("fills")
        if block["type"] == "table" and isinstance(fills, list):
            out["tones"] = [[r, c, TONES.get(str(colour), "info")] for r, c, colour in fills]
        blocks.append(out)
    return {"fingerprint": result.fingerprint, "issued_version": issued_version, "blocks": blocks,
            "sources": sources, "tags": content.tags,
            "trail": None if trail is None else {"entries": trail.entries, "head": trail.head, "intact": trail.intact,
                                                 "problem": trail.problem}}


# ------------------------------------------------------------------------------------------- documents


def documents(records: list[DocumentRecord]) -> list[dict[str, Any]]:
    return [{**r.model_dump(mode="json"), "is_pdf": r.file_name.lower().endswith(".pdf")}
            for r in sorted(records, key=lambda r: (r.doc_type.value, r.doc_id))]


def locate(path: Path, page: int, quote: str, value: str | None = None) -> dict[str, Any]:
    """Where a quote sits on a page, as fractions of the page (top-left origin), for a highlight over its image.

    The quote is searched as the reader recorded it, then by its longest line, then by its opening words; the figure
    itself is the last resort. Which one matched is said, so the screen never claims more than was found."""
    pdf = pdfium.PdfDocument(str(path))
    try:
        if not 1 <= page <= len(pdf):
            raise FileNotFoundError(f"{path.name} has no page {page}")
        width, height = pdf[page - 1].get_size()
    finally:
        pdf.close()
    tries: list[tuple[str, str]] = []
    text = " ".join(quote.split())
    if text:
        tries.append(("quote", text))
        lines = [ln.strip() for ln in quote.splitlines() if len(ln.strip()) >= 12]
        if len(lines) > 1:
            tries.append(("line", max(lines, key=len)))
        words = text.split()
        if len(words) > 8:
            tries.append(("opening", " ".join(words[:8])))
    if value:
        tries.append(("value", value))
    for how, needle in tries:
        boxes = find_text_boxes(path, page, needle[:300])
        if boxes:
            return {"width": width, "height": height, "matched": how, "boxes": [
                {"x": left / width, "y": (height - top) / height, "w": (right - left) / width,
                 "h": (top - bottom) / height} for left, bottom, right, top in boxes[:12]]}
    return {"width": width, "height": height, "matched": None, "boxes": []}

# ------------------------------------------------------------------------------------------- the policy

_SCOPE = {"industry_or_group": "one industry or one business group", "industry": "one industry",
          "group": "one business group", "issue": "one issue"}


def _rule(test: Any) -> str:
    """What a rule asks for, in a line, from its transcribed parameters alone (a run adds the figures)."""
    kind = test.kind
    if kind == "rating_min":
        return (f"Rated {test.min_rating} or above, {' or '.join(test.outlooks)} outlook; a rating older than "
                f"{test.max_age_days} days goes to a reviewer")
    if kind == "metric_min":
        return (f"Post-issue market capitalisation of at least Rs {format(test.min_value, ',f')} {test.unit.value}, "
                f"tested at the {' and the '.join(test.evaluate_at)} of the price band")
    if kind == "profit_years":
        extra = f" ({test.tech_led_years} for a technology-led issuer)" if test.tech_led_years else ""
        return f"A profit in each of the last {test.years} financial years{extra}"
    if kind == "free_float_min":
        return f"Free float after the issue of at least {format(test.min_pct, 'f')}%"
    if kind == "holding_max_pct":
        bound = "below" if test.strict else "at most"
        return f"The bank's holding {bound} {format(test.max_pct, 'f')}% of the post-issue capital"
    if kind == "allotment_max_amount":
        return f"At most Rs {format(test.max_amount, ',f')} {test.unit.value} of allotment in {_SCOPE[test.scope]}"
    if kind == "track_record_min_years":
        return f"At least {test.years} years of operations"
    if kind == "listed_exchange":
        return f"To be listed on {' or '.join(test.exchanges)}"
    if kind == "sast":
        return (f"Disclosure from {format(test.disclosure_pct, 'f')}% of the shares; no holding that triggers an open "
                f"offer ({format(test.open_offer_pct, 'f')}%)")
    if kind == "stop_loss":
        return f"Reviewed if the price falls {format(test.pct, 'f')}% below cost after listing"
    if kind == "limit":
        return "Within the bank's limits " + ", ".join(test.limit_ids)
    if kind == "manual_review":
        dated = " and a dated attestation" if test.attestation else ""
        return f"A reviewer's judgement, recorded with its reason{dated}"
    if kind == "financial_sector_only":
        return test.limit or "Applies only to an issuer in the financial sector"
    return test.title


def policy(profile: ProfileConfig, llm_mode: Any, today: date) -> dict[str, Any]:
    """The rules a run is tested against, the bank's figures they are worked from and the model settings, as the
    profile holds them. Read-only: a run records which version it used when gate G0 confirms it."""
    from ipo_note.policy.engine import _options, readings_to_adopt  # noqa: PLC0415 - only this readout needs them

    cfg, bank, run = profile.policy, profile.bank, profile.run
    meta = cfg.policy
    adoptable = {(c.board, c.test_id) for c in readings_to_adopt(cfg)}
    boards = {}
    for board, tests in cfg.boards.items():
        boards[board] = [{
            "id": t.id, "kind": t.kind, "title": t.title, "clause": t.clause, "section": t.section, "page": t.page,
            "severity": t.severity, "rule": _rule(t),
            "readings": [{"definition": d, "label": label} for d, label in _options(t)],
            "reading_at_g0": (board, t.id) in adoptable,
            "limit_ids": list(getattr(t, "limit_ids", ()) or ())} for t in tests]
    age = (today - bank.as_of).days
    e = bank.exposure
    roles = {role.value: {"model_id": rc.model_id, "allowed_classes": [c.value for c in rc.allowed_classes],
                          "max_tokens": rc.max_tokens, "max_calls_per_run": rc.max_calls_per_run}
             for role, rc in run.llm.roles.items()}
    return {
        "profile": run.profile.value,
        "policy": {"name": meta.name, "synthetic": meta.synthetic, "version": meta.version,
                   "effective_date": plain(meta.effective_date), "source_sha256": meta.source_sha256,
                   "rules_file_sha256": profile.policy_checksum, "transcribed_by": meta.transcribed_by,
                   "transcribed_on": plain(meta.transcribed_on), "not_specified": list(meta.not_specified)},
        "boards": boards,
        "limits": [plain(limit.model_dump()) for limit in cfg.limits],
        "approval": {board: plain(route.model_dump()) for board, route in cfg.approval.items()},
        "bank": {"as_of": plain(bank.as_of), "owner": bank.owner, "source": bank.source, "synthetic": bank.synthetic,
                 "unit": bank.unit.value, "age_days": age, "max_age_days": run.staleness_days_bank_params,
                 "stale": age > run.staleness_days_bank_params, "sha256": profile.files["bank_params"].sha256,
                 "net_worth": plain(bank.net_worth),
                 "paid_up_capital_and_reserves": plain(bank.paid_up_capital_and_reserves),
                 "capital_funds": plain(bank.capital_funds), "bank_paid_up_capital": plain(bank.bank_paid_up_capital),
                 "exposure": {"as_of": plain(e.as_of), "mainboard_ipo_outstanding": plain(e.mainboard_ipo_outstanding),
                              "sme_ipo_outstanding": plain(e.sme_ipo_outstanding),
                              "direct_capital_market": plain(e.direct_capital_market),
                              "capital_market_all_forms": plain(e.capital_market_all_forms),
                              "holdings": len(e.holdings)},
                 "relationships": len(bank.relationships)},
        "model": {"mode": plain(llm_mode), "standing_mode": run.llm.mode.value, "provider": run.llm.provider,
                  "region": run.llm.region, "roles": roles,
                  "budget": {"max_calls_per_run": run.budget.max_calls_per_run,
                             "max_input_tokens_per_run": run.budget.max_input_tokens_per_run,
                             "max_output_tokens_per_run": run.budget.max_output_tokens_per_run,
                             "daily_usd_cap": plain(run.budget.daily_usd_cap),
                             "hard_stop_usd": plain(run.budget.hard_stop_usd)},
                  "classes_that_may_reach_a_model": ["public"]},
        "files": {name: f.sha256 for name, f in sorted(profile.files.items())},
    }
