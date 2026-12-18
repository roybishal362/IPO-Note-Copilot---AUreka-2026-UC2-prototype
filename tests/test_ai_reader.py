"""Synthetic page, graph and export tests. The graph uses the real gateway and a local HTTP stub."""

import json
from dataclasses import replace

import httpx
import pytest
from graph_fixtures import ASHA, build_rig, entries, signoff, to_g1, to_g2
from test_ai_risks import response
from test_pipeline import demo_documents, request

from ipo_note.audit.ledger import AuditAction, file_digest
from ipo_note.config.loader import load_profile
from ipo_note.graph.nodes import make_nodes
from ipo_note.graph.views import g1_view
from ipo_note.llm import reader
from ipo_note.llm.narrate import NarrateOutcome
from ipo_note.llm.types import AIChecks
from ipo_note.pipeline import assemble, write_outputs
from ipo_note.records import BuildClass, Citation
from ipo_note.render.exreport import build_exception_doc, build_exception_workbook
from ipo_note.render.note import build_note
from ipo_note.render.xlsx import build_workbook
from ipo_note.settings import LLMMode, Settings, load_settings

ORIGINAL = "Price Range Rs. 190 to Rs. 200"
OTHER = "Price Range Rs. 191 to Rs. 201"
PERIOD = "Issue Period 15-Oct-2026 to 18-Oct-2026"
PAGE = reader.Page("NSE-1", 1, f"{ORIGINAL} {OTHER} {PERIOD}")
QUOTE = {"field": "band", "value": "191 to 201", "quote": OTHER, "page": "A"}
ANSWER = json.dumps({"fields": [QUOTE]})


def documents():
    docs = demo_documents()
    nse = docs[0]
    for k in ["issue.price_band_low", "issue.price_band_high", "issue.open_date"]:
        cite = Citation(document_id=nse.doc_id, pdf_page=1, quote=PERIOD if k.endswith("date") else ORIGINAL)
        nse.records[k] = nse.records[k].model_copy(update={"citation": cite})
    return docs


@pytest.fixture(scope="module")
def result():
    return assemble(documents(), load_profile(Settings()), request())


def checked(result, rows):
    report = reader.check_fields(rows, result, {"A": PAGE})
    return replace(result, ai_checks=AIChecks(fingerprint=result.fingerprint, second_reader=report))


def test_price_band_isolated(result):
    """Two verified but different price bands leave the original inputs, calculations and findings untouched."""
    baseline = assemble(documents(), load_profile(Settings()), result.request)
    compared = checked(result, [QUOTE])
    assert compared.ai_checks.readings("differs")[0].ai.value == "191 to 201"
    assert compared.inputs == baseline.inputs
    assert compared.calc.metrics == baseline.calc.metrics and compared.calc.checks == baseline.calc.checks
    assert compared.calc.value("issue.size@cap") == baseline.calc.value("issue.size@cap") is not None
    assert compared.fingerprint == baseline.fingerprint and compared.exceptions == baseline.exceptions
    wb, formulas = build_exception_workbook(compared)
    assert "191 to 201" in wb["AI cross-check"]["C4"].value and ORIGINAL in wb["AI cross-check"]["B4"].value
    assert formulas == build_exception_workbook(baseline)[1]
    doc = build_exception_doc(compared)
    text = "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
    assert OTHER in text and ORIGINAL in text and "PDF p. 1" in text


def test_agreement_column_and_metric(result, tmp_path):
    """A normalized range and date agree. The export-only count does not add a calculation or change formulas."""
    rows = [{**QUOTE, "value": "190.00 to 200", "quote": ORIGINAL},
            {"field": "open", "value": "15-Oct-2026", "page": "A", "quote": PERIOD}]
    compared = checked(result, rows)
    assert len(compared.ai_checks.readings("agree")) == 2
    wb, formulas = build_workbook(compared)
    assert formulas == build_workbook(result)[1]
    assert wb["Sources"]["J4"].value == "2nd reader: agrees"
    assert any(c.value == "Yes" for c in wb["Sources"]["J"])
    assert "AI cross-check" not in build_exception_workbook(compared)[0]
    write_outputs(compared, tmp_path)
    assert json.loads((tmp_path/"metrics.json").read_text(encoding="utf8"))[-1]["value"] == "2"
    assert "ai.second_reader.agree" not in compared.calc.metrics


def test_missing_proposal_only_in_note(result):
    """A supported proposal for a missing close date never fills in the engine fact."""
    row = {"field": "close", "value": "18-Oct-2026", "page": "A", "quote": PERIOD}
    compared = checked(result, [row])
    assert compared.ai_checks.readings("proposed")[0].code is None
    assert compared.facts.get("issue.close_date") is None
    text = "\n".join(c.text for t in build_note(compared).tables for r in t.rows for c in r.cells)
    assert "AI-proposed, not used in calculations: 18-Oct-2026 (NSE-1, PDF p. 1)" in text


@pytest.mark.parametrize("rows,why", [
    ([{**QUOTE, "page": "B"}], "quote not found"),
    ([{**QUOTE, "quote": "unrelated words"}], "quote not found"),
    ([{**QUOTE, "value": "191 to 999"}], "unsupported value"),
    ([QUOTE, QUOTE], "duplicate field"),
    ([{"field": "made_up"}], "not returned"),
])
def test_reader_drops(result, rows, why):
    report = checked(result, rows).ai_checks.second_reader
    assert not report.fields and len(report.dropped) == 12 and report.dropped["band"] == why


@pytest.fixture
def rig(tmp_path):
    rig = build_rig(tmp_path, documents=documents)
    rig.rt.settings = rig.settings.model_copy(update={"ai_second_reader": True, "llm_mode": LLMMode.GROQ,
                                                      "groq_api_key": "synthetic"})
    rig.rt._narrator = lambda *_: NarrateOutcome(None, "not_used", "isolated reader test")
    try:
        yield rig
    finally:
        rig.close()


@pytest.mark.parametrize("cls", [c for c in BuildClass if c is not BuildClass.PUBLIC])
def test_non_public_page_never_opened_or_sent(rig, result, cls, monkeypatch):
    """Even a public fact cannot authorize a page from a registry entry classified as non-public."""
    from graph_fixtures import demo_records

    doc = demo_records()[0].model_copy(update={"build_class": cls})
    monkeypatch.setattr(reader, "file_digest", lambda _: pytest.fail("opened non-public document"))
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: pytest.fail("sent non-public document"))
    pages = reader.cited_pages(result, [doc], rig.pack)
    assert reader.page_inputs(pages) == []


def test_only_cited_pages_and_no_engine_answers(rig, result, monkeypatch):
    from graph_fixtures import demo_records
    from types import SimpleNamespace

    file = rig.pack/"public.pdf"
    file.write_bytes(b"local fixture")
    doc = demo_records()[0].model_copy(update={"relative_path": file.name, "sha256": file_digest(file)})
    pdf = SimpleNamespace(page_count=2, page=lambda n: SimpleNamespace(text="Page text only" if n == 1 else "Private"))
    monkeypatch.setattr(reader, "extract_pdf_text", lambda *a, **kw: pdf)
    prompts = reader.page_inputs(reader.cited_pages(result, [doc], rig.pack))
    assert [p.text for p in prompts] == ["PAGE A\nPage text only"]
    file.write_bytes(b"changed")
    assert reader.cited_pages(result, [doc], rig.pack) == {}


@pytest.mark.parametrize("kind", ["timeout", "429", "http", "bad_json", "empty", "envelope"])
def test_ai_failure_reader(rig, monkeypatch, kind):
    """Failure still reaches G1 with only one failed model entry and no added check."""
    monkeypatch.setattr(reader, "cited_pages", lambda *_: {"A": PAGE})
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: response(kind, ANSWER))
    st = to_g1(rig)
    assert st.gate == "G1" and "ai_checks" not in rig.values()
    calls = entries(rig, AuditAction.MODEL_CALL)
    assert len(calls) == 1 and calls[0].detail["reason"] and calls[0].detail["status"] == "failed"
    assert all(v is None or isinstance(v, (int, str, bool)) for v in calls[0].detail.values())


def test_flag_off_no_state_no_call(rig, monkeypatch, tmp_path):
    assert not load_settings({}, dotenv_path=tmp_path/"none").ai_second_reader
    monkeypatch.setattr(reader, "cited_pages", lambda *_: pytest.fail("unexpected read"))
    rig.rt.settings = rig.rt.settings.model_copy(update={"ai_second_reader": False})
    to_g1(rig)
    assert "ai_checks" not in rig.values() and "ai_cross_checks" not in g1_view(rig.values(), rig.rt)
    assert not entries(rig, AuditAction.MODEL_CALL)
    rig.rt.settings = rig.rt.settings.model_copy(update={"ai_second_reader": True, "llm_mode": LLMMode.OFF})
    assert make_nodes(rig.rt)["second_read"](rig.values()) == {}


def test_unavailable_pages_retire_stale_result(rig, monkeypatch):
    """A changed fingerprint and unreadable PDF must clear earlier checks without a provider call."""
    rig.rt.settings = rig.rt.settings.model_copy(update={"ai_second_reader": False})
    to_g1(rig)
    rig.rt.settings = rig.rt.settings.model_copy(update={"ai_second_reader": True})

    def unavailable(*args):
        raise OSError("fixture removed")

    monkeypatch.setattr(reader, "cited_pages", unavailable)
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: pytest.fail("no pages to send"))
    prior = {"fingerprint": "previous", "second_reader": {"fields": [], "dropped": {}}}
    update = make_nodes(rig.rt)["second_read"]({**rig.values(), "ai_checks": prior})
    assert update["ai_checks"] is None and not entries(rig, AuditAction.MODEL_CALL)


def test_g2_return_reuses_reader_after_g1_decisions(rig, monkeypatch):
    """A verified difference is visible before G1, does not block review and survives a return without another call."""
    requests = []

    def post(*args, **kwargs):
        requests.append(kwargs["json"])
        return response("ok", ANSWER)

    monkeypatch.setattr(reader, "cited_pages", lambda *_: {"A": PAGE})
    monkeypatch.setattr(httpx.Client, "post", post)
    st = to_g2(rig)
    assert st.gate == "G2" and rig.values()["ai_checks"]["fingerprint"] == st.fingerprint
    cmd = signoff("g2.submit", st, verdict="return", comment="Review this version again.")
    returned = rig.engine.answer(st.run_id, cmd, ASHA)
    assert returned.gate == "G1" and len(requests) == 1 and requests[0]["max_completion_tokens"] == 3000
    view = g1_view(rig.values(), rig.rt)
    assert view["can_complete"] and view["ai_cross_checks"][0]["ai"]["quote"] == OTHER
    assert len(entries(rig, AuditAction.MODEL_CALL)) == 1


def test_public_demo_contract_and_heading(tmp_path):
    """All twelve independently specified readings agree, even with the BRLM heading in the answer."""
    from ipo_note.graph.runtime import ingest_pack
    from ipo_note.pipeline import extract_pack
    from ipo_note.settings import REPO_ROOT

    pack = REPO_ROOT/"samples/packs/demo-optics"
    records = ingest_pack(pack, tmp_path, tmp_path)
    docs, problems = extract_pack(records, pack, tmp_path)
    result = assemble(docs, load_profile(Settings()), records=records, problems=problems)
    pages = reader.cited_pages(result, records, pack)
    names = "Book Running Lead Managers Demo Capital Limited and Sample Securities Limited"
    period = "Issue Period 02-Nov-2026 to 04-Nov-2026"
    samples = [
        ("lot", "B", "36", "Bid Lot 36"),
        ("band", "B", "390 to 410", "Price Range Rs. 390 to Rs. 410"),
        ("size", "C", "4206000", "Total Issue Size (1+2+3+4) 42,06,000"),
        ("fresh", "D", "2000000", "Fresh Issue(1) Up to 2,000,000"),
        ("ofs", "D", "4000000", "Offer for Sale(2) Up to 4,000,000"),
        ("anchor", "C", "1794000", "Anchor portion of 17,94,000"),
        ("qib", "C", "1196000", "QIB Not more than 11,96,000"),
        ("nib", "C", "897000", "NIB (Total) Not less than 8,97,000"),
        ("retail", "C", "2093000", "Retail Not less than 20,93,000"),
        ("open", "A", "02-Nov-2026", period),
        ("close", "A", "04-Nov-2026", period),
        ("brlms", "B", names, names),
    ]
    rows = [dict(field=k, page=p, value=v, quote=q) for k, p, v, q in samples]
    report = reader.check_fields(rows, result, pages)
    assert not report.dropped
    assert report.count("agree") == 12
    assert report.count("differs") == 0
    assert report.fields[-1].ai.value == "Demo Capital Limited and Sample Securities Limited"
    lot = dict(field="lot", page="B", value="36 Equity Shares", quote="Bid Lot 36 Equity Shares")
    assert reader.check_fields([lot], result, pages).count("agree") == 1
    assert "lot" in reader.check_fields([{**lot, "quote": "Bid Lot 36"}], result, pages).dropped


def test_strict_reader_request_and_unverified_slot(rig, monkeypatch):
    """The request fixes field names only. Missing and unsupported values are still dropped independently."""
    sent = []

    def post(*args, **kwargs):
        sent.append(kwargs["json"])
        fields = {k: {"page": "", "quote": "", "value": ""} for k in reader.TERMS}
        fields["band"] = {"page": "A", "quote": ORIGINAL, "value": "190 to 200"}
        fields["lot"] = {"page": "A", "quote": ORIGINAL, "value": "12345"}
        return response("ok", json.dumps({"fields": fields}))

    monkeypatch.setattr(reader, "cited_pages", lambda *_: {"A": PAGE})
    monkeypatch.setattr(httpx.Client, "post", post)
    to_g1(rig)
    fmt = sent[0]["response_format"]["json_schema"]
    assert fmt["name"] == "issue_terms"
    assert fmt["strict"] and fmt["schema"]["properties"]["fields"]["required"] == list(reader.TERMS)
    report = rig.values()["ai_checks"]["second_reader"]
    assert len(report["fields"]) == 1 and report["fields"][0]["status"] == "agree"
    assert len(report["dropped"]) == 11 and report["dropped"]["lot"] == "unsupported value"
    assert "ai_cross_checks" not in g1_view(rig.values(), rig.rt)
