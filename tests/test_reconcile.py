"""Reconciliation against a bank's own working, note and exposure deck (design v3, F9).

The end-to-end tests run the demo pipeline against a synthetic reference with seeded errors (reference_fixtures.py)
and check that each error is found with the right kind and explained from the documents. The unit tests cover the
formula evaluator, the reference map's validation and the readers."""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook
from pydantic import ValidationError
from reference_fixtures import board_records, reference_set, sources
from test_pipeline import demo_documents, request

from ipo_note.config.loader import load_profile
from ipo_note.pipeline import assemble, write_outputs
from ipo_note.reconcile.engine import DiffKind, ReconciliationReport, same_name
from ipo_note.reconcile.formula import CellRef, Evaluator, evaluate_formula, references
from ipo_note.reconcile.reference import ReferenceSet, ReferenceWorkbook, SourcePages
from ipo_note.reconcile.refmap import ReferenceMap
from ipo_note.records import BuildClass, DocType, ExceptionCategory, ExtractedFieldRecord, ExtractionMethod
from ipo_note.settings import load_settings
from ipo_note.verify.facts import DocumentFields

D = Decimal
S = "Summary sheet "


# ------------------------------------------------------------------------------------------ fixtures


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


def documents() -> list[DocumentFields]:
    return [DocumentFields(d.doc_id, d.doc_type, {**d.records, **board_records()}) if d.doc_id == "RHP-1" else d
            for d in demo_documents()]


@pytest.fixture(scope="module")
def run(profile, tmp_path_factory):
    folder = tmp_path_factory.mktemp("reference")
    return assemble(documents(), profile, request(), reference=reference_set(folder))


@pytest.fixture(scope="module")
def report(run) -> ReconciliationReport:
    assert run.reconciliation is not None
    return run.reconciliation


def by_id(report: ReconciliationReport) -> dict[str, object]:
    return {c.item_id: c for c in report.comparisons}


# ------------------------------------------------------------------------------- seeded errors are found


@pytest.mark.parametrize(("item", "kind"), [
    ("W.issue_size", DiffKind.AGREES),
    ("W.fresh", DiffKind.AGREES),
    ("W.ofs", DiffKind.LINK_ERROR),
    ("W.size_check", DiffKind.CONSEQUENTIAL),
    ("W.anchor", DiffKind.UNSUPPORTED),
    ("W.application", DiffKind.LOT_ROUNDING),
    ("W.free_float", DiffKind.BASIS),
    ("W.allotment_25x", DiffKind.IMMATERIAL),
    ("W.anchor_actual", DiffKind.UNFILLED),
    ("W.policy_profit", DiffKind.POLICY_MISQUOTE),
    ("W.gmp", DiffKind.TEMPLATE_CHANGED),
    ("integrity.summary_sheet.broken", DiffKind.BROKEN_TEMPLATE),
    ("integrity.summary_sheet.labels", DiffKind.MISLABELLED),
    ("integrity.summary_sheet.days", DiffKind.MISLABELLED),
    ("integrity.summary_sheet.typed", DiffKind.TYPED_CONSTANT),
    ("N.issue.size", DiffKind.AGREES),
    ("N.upper_band.size", DiffKind.TRANSCRIPTION),
    ("consistency.note.issue_size_cap", DiffKind.INTERNAL),
    ("N.peers.alpha_optics_limited.ronw", DiffKind.COPIED),
    ("N.peers.beta_imaging_limited.ronw", DiffKind.COPIED),
    ("N.peers.gamma_sensors_limited.ronw", DiffKind.AGREES),
    ("N.peers.alpha_optics_limited.eps_rs", DiffKind.AGREES),
    ("N.directors.ravi_menon", DiffKind.AGREES),
    ("N.directors.asha_rao", DiffKind.DESIGNATION),
    ("N.directors.meera_iyer", DiffKind.DESIGNATION),
    ("N.directors.vikram_shah", DiffKind.DESIGNATION),
    ("N.directors.omitted", DiffKind.OMITTED),
    ("D.cme_share", DiffKind.INTERNAL),
    ("D.cme_share.amount", DiffKind.AGREES),
    ("D.cme_share.as_of", DiffKind.AGREES),
])
def test_each_seeded_error_is_found_with_its_kind(report, item, kind):
    found = by_id(report)
    assert item in found, f"{item} was not compared"
    assert found[item].kind is kind, (item, found[item].kind, found[item].explanation)


def test_the_explanations_come_from_the_documents_and_the_working_itself(report):
    c = by_id(report)
    assert "takes its value from B3" in c["W.ofs"].explanation and "offer for sale" in c["W.ofs"].explanation
    assert "the working's own formula gives 120.00" in c["W.size_check"].explanation  # re-evaluated, link corrected
    assert c["W.size_check"].causes == ("Summary sheet!B5",)
    assert "printed in none of the source documents" in c["W.anchor"].explanation
    assert "not a whole number of lots of 75" in c["W.application"].explanation
    assert "template basis" in c["W.free_float"].explanation
    assert "'Listing gains'" in c["W.gmp"].explanation
    assert "uses 85%" in c["integrity.summary_sheet.labels"].explanation  # the rate that contradicts the label
    assert "count 2 days in B12" in c["integrity.summary_sheet.days"].explanation
    assert "paid-up capital and reserves" in c["integrity.summary_sheet.typed"].explanation
    assert "copied from EPS" in c["N.peers.alpha_optics_limited.ronw"].explanation
    assert "appear to be swapped" in c["N.directors.asha_rao"].explanation
    assert "nominee director is not independent" in c["N.directors.vikram_shah"].explanation.lower()
    assert "Kiran Das" in c["N.directors.omitted"].explanation
    assert "26.80%" in c["D.cme_share"].explanation and "26.07%" in c["D.cme_share"].explanation
    assert "p.?" not in c["W.policy_profit"].explanation  # a rule without a page number is not given one


def test_severities_follow_the_kind_and_a_consequence_takes_its_causes(report):
    c = by_id(report)
    assert c["W.ofs"].severity == "major" and c["W.size_check"].severity == "major"  # caused by a link error
    assert c["W.free_float"].severity == "minor" and c["W.allotment_25x"].severity == "info"
    assert all(x.severity is None for x in report.comparisons if x.kind is DiffKind.AGREES)


def test_the_headline_counts_values_and_template_findings_separately(report):
    values = [c for c in report.values if c.kind not in (DiffKind.NOT_COMPARED, DiffKind.TEMPLATE_CHANGED)]
    assert report.headline.startswith(f"{len(values)} values compared with the bank's reference: ")
    assert "5 findings on the reference documents themselves" in report.headline  # 4 template, 1 contradiction
    assert "1 not compared" in report.headline and "rating rationale" not in report.headline  # no rating supplied


def test_a_typed_figure_that_a_source_prints_is_not_called_unsupported(profile, tmp_path):
    refs = reference_set(tmp_path)
    printed = SourcePages("ANCHOR-2", "the anchor letter", ("Anchor portion: Rs 36.12 crore",))
    refs = dataclasses.replace(refs, sources=(*sources(), printed))
    result = assemble(documents(), profile, request(), reference=refs)
    assert result.reconciliation is not None
    assert by_id(result.reconciliation)["W.anchor"].kind is DiffKind.TRANSCRIPTION


# --------------------------------------------------------------------------------- the run around it


def test_findings_reach_the_exceptions_grouped_and_never_critical(run):
    recs = [e for e in run.exceptions if e.category is ExceptionCategory.RECONCILIATION
            and e.subject.startswith("reference.")]
    assert recs and all(e.severity != "critical" for e in recs)
    copied = next(e for e in recs if e.code == "copied_column")
    assert "2 items" in copied.title and copied.detail.count("copied from EPS") == 2  # one decision, two rows
    designations = [e for e in recs if e.code == "designation_error"]
    assert len(designations) == 1 and "3 items" in designations[0].title
    assert all(e.code != "agrees" for e in recs)
    assert next(e for e in recs if e.code == "link_error").note  # what the reviewer should do


def test_the_reconciliation_is_part_of_the_run_fingerprint_and_deterministic(profile, run, tmp_path):
    again = assemble(documents(), profile, request(), reference=reference_set(tmp_path))
    assert again.fingerprint == run.fingerprint
    assert again.reconciliation is not None and run.reconciliation is not None
    assert again.reconciliation.fingerprint == run.reconciliation.fingerprint
    without = assemble(documents(), profile, request())
    assert without.reconciliation is None and without.fingerprint != run.fingerprint


def test_no_reference_documents_means_no_reconciliation(profile):
    result = assemble(documents(), profile, request(), reference=ReferenceSet())
    assert result.reconciliation is None
    assert not [e for e in result.exceptions if e.subject.startswith("reference.")]


def test_a_profile_without_a_map_does_not_reconcile(profile, tmp_path):
    bare = dataclasses.replace(profile, reference=None)
    assert assemble(documents(), bare, request(), reference=reference_set(tmp_path)).reconciliation is None


def test_the_run_record_carries_the_reconciliation(run, tmp_path):
    written = {p.name for p in write_outputs(run, tmp_path)}
    assert "reconciliation.json" in written
    data = json.loads((tmp_path / "reconciliation.json").read_text(encoding="utf-8"))
    assert data["fingerprint"] == run.reconciliation.fingerprint and len(data["comparisons"]) > 20
    summary = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))["reconciliation"]
    assert summary["headline"] == run.reconciliation.headline


def test_the_working_lists_every_comparison(run, tmp_path):
    from openpyxl import load_workbook

    from ipo_note.render.xlsx import write_workbook

    book = write_workbook(run, tmp_path, verify=False)
    ws = load_workbook(book.path)["Reconciliation"]
    texts = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert "Against the bank's reference" in texts and run.reconciliation.headline in texts
    assert sum(1 for t in texts if t == "Link error") == 1
    assert sum(1 for t in texts if t == "Agrees") == run.reconciliation.agreed


# ------------------------------------------------------------------------ the rating rationale against the RHP

CR = D(10) ** 7
# The RHP for FY2026 (Rs crore): revenue 250, EBITDA 60, PAT 40, net worth 180, borrowings 30 + 24, finance costs 5.
RHP_FY2026 = {"rhp.revenue": 250, "rhp.ebitda": 60, "rhp.pat": 40, "rhp.net_worth": 180,
              "rhp.borrowings_long_term": 30, "rhp.borrowings_short_term": 24, "rhp.finance_costs": 5}
# The agency's figures: one agrees, one is within 0.5%, three are apart (one on the agency's adjusted basis), a ratio
# agrees, and one year is not in the RHP at all.
AGENCY = [("rating.kfi.operating_income", "FY2026", D(250) * CR, "rupee", None),
          ("rating.kfi.pat", "FY2026", D("40.10") * CR, "rupee", None),
          ("rating.kfi.ebitda", "FY2026", D(63) * CR, "rupee", None),
          ("rating.kfi.pat_margin", "FY2026", D("16.00"), "percent", None),
          ("rating.kfi.gearing", "FY2026", D("0.36"), "times",
           "the agency's figure, printed 0.36 (its own adjusted basis)"),
          ("rating.kfi.interest_coverage", "FY2026", D("11.80"), "times", None),
          ("rating.kfi.pat", "FY2023", D(12) * CR, "rupee", None)]


def periodic(field_id: str, period: str, value: Decimal, unit: str, *, note: str | None = None,
             build_class: BuildClass = BuildClass.PUBLIC) -> ExtractedFieldRecord:
    return ExtractedFieldRecord(field_id=field_id, name=field_id, value=value, unit=unit, period=period,
                                method=ExtractionMethod.TABLE, evidence_confidence=0.95, build_class=build_class,
                                note=note)


@pytest.fixture(scope="module")
def cross_run(profile, tmp_path_factory):
    statements = {f"{k}@FY2026": periodic(k, "FY2026", D(v) * CR, "rupee") for k, v in RHP_FY2026.items()}
    rating = {f"{f}@{p}": periodic(f, p, v, u, note=n, build_class=BuildClass.LICENSED) for f, p, v, u, n in AGENCY}
    docs = [DocumentFields(d.doc_id, d.doc_type, {**d.records, **statements}) if d.doc_id == "RHP-1" else d
            for d in documents()]
    docs.append(DocumentFields("RATING-1", DocType.RATING_RATIONALE, rating))
    return assemble(docs, profile, request(), reference=reference_set(tmp_path_factory.mktemp("cross")))


@pytest.mark.parametrize(("item", "kind"), [
    ("cross.operating_income.FY2026", DiffKind.AGREES),
    ("cross.pat.FY2026", DiffKind.IMMATERIAL),
    ("cross.ebitda.FY2026", DiffKind.CROSS_DOCUMENT),
    ("cross.pat_margin.FY2026", DiffKind.AGREES),
    ("cross.gearing.FY2026", DiffKind.CROSS_DOCUMENT),
    ("cross.interest_coverage.FY2026", DiffKind.CROSS_DOCUMENT),
])
def test_rating_figures_against_the_rhp(cross_run, item, kind):
    assert by_id(cross_run.reconciliation)[item].kind is kind


def test_rating_differences_are_explained_and_kept_apart(cross_run):
    report = cross_run.reconciliation
    items = by_id(report)
    gearing = items["cross.gearing.FY2026"].explanation
    assert "0.36" in gearing and "the agency's own adjusted basis" in gearing and "0.30" in gearing
    assert "The RHP's restated figures govern" in items["cross.ebitda.FY2026"].explanation
    assert items["cross.ebitda.FY2026"].doc_id == "RATING-1" and items["cross.ebitda.FY2026"].source == "documents"
    assert "cross.pat.FY2023" not in items  # a year the RHP does not cover is not compared
    assert "beyond rounding in 3 of 6 figures" in report.headline
    assert not any(c.item_id.startswith("cross.") for c in report.values)  # never the bank's own differences
    found = [e for e in cross_run.exceptions if e.subject.startswith("reference.documents.")]
    assert found and all(not e.blocks_approval and e.category is ExceptionCategory.RECONCILIATION for e in found)


# ------------------------------------------------------------------------------------------ readers


def test_formulas_saved_without_a_result_are_evaluated(tmp_path):
    from reference_fixtures import write_working

    wb = ReferenceWorkbook.read("W", write_working(tmp_path / "w.xlsx"))
    assert {str(c) for c in wb.computed} >= {"Summary sheet!B5", "Summary sheet!B6"}
    assert wb.value(CellRef(S, "B6")) == D(160)
    assert wb.value(CellRef(S, "B13")) is None  # a broken formula stays blank


def test_hidden_sheets_are_never_read(tmp_path):
    book = Workbook()
    book.active.title = "Visible"
    book.active["A1"] = "shown"
    hidden = book.create_sheet("Private")
    hidden["A1"] = "DEMO-HIDDEN-VALUE"
    hidden.sheet_state = "hidden"
    book.save(tmp_path / "h.xlsx")
    wb = ReferenceWorkbook.read("H", tmp_path / "h.xlsx")
    assert list(wb.book.sheets) == ["Visible"]
    assert all("DEMO-HIDDEN-VALUE" != c.value for _, c in wb.cells())


def test_sheet_names_match_whatever_their_trailing_spaces(tmp_path):
    from reference_fixtures import write_working

    wb = ReferenceWorkbook.read("W", write_working(tmp_path / "w.xlsx"))
    at = wb.resolve(CellRef.parse("Summary sheet!B3"))
    assert at is not None and at.sheet == S and str(at) == "Summary sheet!B3"


@pytest.mark.parametrize(("a", "b", "same"), [
    ("Cecilia D'Souza", "Cecilia D’Souza", True),
    ("Data Patterns (India) Limited", "Data Patterns (India) Ltd.", True),
    ("Alpha Optics Limited", "Alpha Optics", True),
    ("Alpha Optics Limited", "Beta Optics Limited", False),
])
def test_names_match_across_spellings(a, b, same):
    assert same_name(a, b) is same


# ------------------------------------------------------------------------------------------ formulas


def values(**cells: str) -> dict[CellRef, Decimal | None]:
    return {CellRef("S", k): (D(v) if v else None) for k, v in cells.items()}


@pytest.mark.parametrize(("formula", "expected"), [
    ("B1*85%*6.5%*2/365", D(120) * D("0.85") * D("0.065") * 2 / 365),
    ("B1+B2", D(160)),
    ("-2^2", D(4)),  # Excel: the sign binds before the power
    ("SUM(B1:B3)", D(160)),  # a blank inside a range is skipped
    ("ROUND(B1/7,2)", D("17.14")),
    ("MIN(B1,B2)", D(40)),
    ("B9", D(0)),  # a blank cell on its own counts as zero
    ("#REF!*2", None),
    ("LOG10(B1)", None),  # not evaluated, never guessed
    ("IF(B1>0,1,2)", None),
])
def test_the_evaluator(formula, expected):
    result = evaluate_formula(formula, "S", values(B1="120", B2="40", B3=""))
    if expected is None:
        assert result is None
    else:
        assert result is not None and abs(result - expected) < D("1e-20")


def test_the_evaluator_recomputes_only_what_an_override_reaches():
    formulas = {CellRef("S", "B3"): "B1+B2", CellRef("S", "B4"): "B3*2", CellRef("S", "B5"): "B1"}
    stored = {CellRef("S", "B1"): D(120), CellRef("S", "B2"): D(40), CellRef("S", "B3"): D(999),
              CellRef("S", "B4"): D(999), CellRef("S", "B5"): D(7)}
    ev = Evaluator(formulas.get, stored.get)
    assert ev.evaluate(CellRef("S", "B4"), {CellRef("S", "B2"): D(80)}) == D(400)  # (120 + 80) x 2
    assert ev.evaluate(CellRef("S", "B5"), {CellRef("S", "B2"): D(80)}) == D(7)  # untouched: the stored value


def test_references_expand_ranges_and_quoted_sheet_names():
    refs = references("SUM('Summary sheet '!$B$1:B3)+Other!C2+D4", "S")
    assert [str(r) for r in refs] == ["Summary sheet!B1", "Summary sheet!B2", "Summary sheet!B3", "Other!C2", "S!D4"]


# ---------------------------------------------------------------------------------------- the map


def base_map(**working: object) -> dict:
    items = working.pop("items", [{"id": "W.a", "label": "Issue size", "at": "S!B1", "ours": "issue.size@cap"}])
    return {"version": 1, "template": "Test template", "working": {"sheets": ["S"], "items": items, **working}}


def test_a_valid_map_loads_with_defaults():
    m = ReferenceMap.model_validate(base_map())
    assert m.working is not None and m.working.items[0].type == "cell"


@pytest.mark.parametrize(("change", "message"), [
    ({"items": [{"id": "W.a", "label": "Issue size", "at": "S!B1", "ours": "issue.size@cap"},
                {"id": "W.a", "label": "Issue size again", "at": "S!B2", "ours": "issue.size@cap"}]}, "W.a"),
    ({"items": [{"id": "W.a", "label": "Issue size", "at": "S!B1", "ours": "x; import os"}]}, "ours"),
    ({"items": [{"type": "text", "id": "W.t", "label": "Issue text", "at": "S!B1", "pattern": "no group",
                 "values": [{"group": "v", "ours": "issue.size@cap"}]}]}, "group"),
    ({"items": [{"type": "sum", "id": "W.s", "label": "Sum of cells", "at": "S!B1"}]}, "type"),
])
def test_a_bad_map_is_refused_with_the_reason(change, message):
    with pytest.raises(ValidationError) as err:
        ReferenceMap.model_validate(base_map(**change))
    assert message in str(err.value)


def test_the_demo_map_loads_through_the_profile(profile):
    assert profile.reference is not None and "reference" in profile.files
    assert {i.id for i in profile.reference.working.items} >= {"W.issue_size", "W.ofs", "W.policy_profit"}
    assert Path(profile.files["reference"].path).name == "reference.yaml"
