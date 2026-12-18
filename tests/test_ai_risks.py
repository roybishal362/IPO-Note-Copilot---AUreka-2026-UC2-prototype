"""Optional AI steps on synthetic documents. All provider responses are local fixtures."""

import json
from dataclasses import replace

import httpx
import pytest
from graph_fixtures import build_rig, entries, to_g1
from test_pipeline import demo_documents, request

from ipo_note.audit.ledger import AuditAction
from ipo_note.config.loader import load_profile
from ipo_note.graph.nodes import make_nodes
from ipo_note.llm.narrate import NarrateOutcome
from ipo_note.llm.risks import check_risks, risk_inputs
from ipo_note.llm.types import AIChecks
from ipo_note.pipeline import assemble, write_outputs
from ipo_note.records import BuildClass, Citation
from ipo_note.render.note import build_note
from ipo_note.settings import LLMMode, Settings, load_settings

BULLET = {"text": "A lost contract could put sales under pressure.", "risk_ids": [1],
          "quote": "depend on a few customers"}
VALID = json.dumps({"bullets": [BULLET]})


def documents(cls=BuildClass.PUBLIC):
    docs = demo_documents()
    rhp = docs[1]
    for key, record in rhp.records.items():
        if key.startswith("rhp.risk_factors#"):
            cite = Citation(document_id=rhp.doc_id, pdf_page=4, printed_page="1", quote=record.value)
            rhp.records[key] = record.model_copy(update={"citation": cite, "build_class": cls})
    return docs


@pytest.fixture(scope="module")
def result():
    return assemble(documents(), load_profile(Settings()), request())


def test_risk_accept_and_fingerprint(result, tmp_path):
    """A checked claim carries the issuer's page, changes no fingerprint and adds just one JSON file."""
    _, evidence = risk_inputs(result)
    brief = check_risks([BULLET], evidence, set())
    checked = replace(result, ai_checks=AIChecks(fingerprint=result.fingerprint, risks=brief))
    assert checked.fingerprint == result.fingerprint and checked.exceptions == result.exceptions
    assert checked.calc == result.calc and checked.inputs == result.inputs
    text = "\n".join(p.text for p in build_note(checked).paragraphs)
    assert "Key risks for the committee (AI" in text and "(Risk factor 1, RHP p. 1)" in text
    assert "No language model has written" not in text
    assert {p.name for p in write_outputs(checked, tmp_path)} == {
        "run.json", "metrics.json", "checks.json", "compliance.json", "exceptions.json", "ai_checks.json"}


@pytest.mark.parametrize("change, reason", [
    ({"risk_ids": [1, 404]}, "wrong id"),
    ({"risk_ids": [2]}, "quote not found"),
    ({"quote": "different excerpt from the issuer"}, "quote not found"),
    ({"text": "Losses could exceed 98765."}, "unsupported figure"),
    ({"text": "word " * 46}, "too long"),
    ({"text": "We recommend buying."}, "invalid text or advice"),
    ({"text": "Unsafe\u0000text"}, "invalid text or advice"),
])
def test_risk_drop(result, change, reason):
    """Each invalid claim is counted once and cannot suppress a valid neighbour."""
    _, evidence = risk_inputs(result)
    brief = check_risks([{**BULLET, **change}, BULLET], evidence, set())
    assert brief.dropped == (reason,)
    assert [b.text for b in brief.bullets] == [BULLET["text"]]


def test_empty_brief_omitted_and_explained(result):
    _, evidence = risk_inputs(result)
    brief = check_risks([{}], evidence, set())
    checked = replace(result, ai_checks=AIChecks(fingerprint=result.fingerprint, risks=brief))
    text = "\n".join(p.text for p in build_note(checked).paragraphs)
    assert "No AI risk bullet passed" in text and "Key risks for the committee" not in text


def test_non_public_page_excluded_from_risk_brief():
    result = assemble(documents(BuildClass.INTERNAL), load_profile(Settings()), request())
    assert risk_inputs(result) == ([], {})


def test_risk_flag_is_opt_in(tmp_path):
    assert not load_settings({}, dotenv_path=tmp_path/"none").ai_risks
    assert load_settings({"IPO_NOTE_AI_RISKS": "on"}, dotenv_path=tmp_path/"none").ai_risks


def response(kind, text):
    if kind == "timeout":
        raise httpx.ReadTimeout("test")
    if kind in ("429", "http"):
        return httpx.Response(429 if kind == "429" else 502, text="untrusted provider error")
    if kind == "envelope":
        return httpx.Response(200, content=b"{")
    content = {"bad_json": "{", "empty": "", "empty_list": '{"bullets":[]}'}.get(kind, text)
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                     "usage": {"prompt_tokens": 70, "completion_tokens": 63,
                                               "completion_tokens_details": {"reasoning_tokens": 20}}})


@pytest.fixture
def rig(tmp_path):
    r = build_rig(tmp_path, documents=documents)
    r.rt.settings = r.settings.model_copy(update={"ai_risks": True, "llm_mode": LLMMode.GROQ,
                                                 "groq_api_key": "synthetic"})
    r.rt._narrator = lambda *_: NarrateOutcome(None, "not_used", "isolated risk test")
    try:
        to_g1(r)
        yield r
    finally:
        r.close()


@pytest.mark.parametrize("kind", ["timeout", "429", "http", "bad_json", "empty", "envelope", "empty_list"])
def test_ai_failure_risks(rig, kind, monkeypatch, tmp_path):
    """Provider errors produce one scalar failed event and the same machine outputs as a disabled step."""
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: response(kind, VALID))
    state = rig.values()
    result = rig.rt.result(state)
    before = write_outputs(result, tmp_path/"before")
    update = make_nodes(rig.rt)["narrate"](state)
    after = write_outputs(rig.rt.with_narrative(result, update), tmp_path/"after")
    assert {x.name: x.read_bytes() for x in before} == {x.name: x.read_bytes() for x in after}
    assert "ai_checks" not in update
    calls = entries(rig, AuditAction.MODEL_CALL)
    assert len(calls) == 1
    detail = calls[0].detail
    assert detail["status"] == "failed" and detail["reason"]
    assert all(v is None or isinstance(v, (str, int, bool)) for v in detail.values())


def test_risk_off_and_kill_switch_are_no_ops(rig, monkeypatch):
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: pytest.fail("unexpected call"))
    settings = rig.rt.settings
    for setting in [{"ai_risks": False}, {"llm_mode": LLMMode.OFF}]:
        rig.rt.settings = settings.model_copy(update=setting)
        assert "ai_checks" not in make_nodes(rig.rt)["narrate"](rig.values())
    assert not entries(rig, AuditAction.MODEL_CALL)


def test_risk_call_metered_and_cached(rig, monkeypatch):
    requests = []

    def post(*args, **kwargs):
        requests.append(kwargs["json"])
        return response("ok", VALID)

    monkeypatch.setattr(httpx.Client, "post", post)
    node = make_nodes(rig.rt)["narrate"]
    state = rig.values()
    update = node(state)
    assert update["ai_checks"]["risks"]["bullets"][0]["text"] == BULLET["text"]
    node({**state, **update})
    assert len(requests) == 1 and requests[0]["max_completion_tokens"] == 1500
    assert entries(rig, AuditAction.MODEL_CALL)[0].detail["reasoning_tokens"] == 20


def test_strict_risk_request_still_checks_each_quote(rig, monkeypatch):
    """A structurally valid answer may include a fabricated quotation. Reject only that bullet."""
    sent = []

    def post(*args, **kwargs):
        sent.append(kwargs["json"])
        false_quote = dict(BULLET, quote="this passage does not occur")
        return response("ok", json.dumps({"bullets": [false_quote, BULLET]}))

    monkeypatch.setattr(httpx.Client, "post", post)
    update = make_nodes(rig.rt)["narrate"](rig.values())
    fmt = sent[0]["response_format"]["json_schema"]
    assert fmt["strict"] and fmt["name"] == "risk_brief"
    schema = fmt["schema"]
    assert schema["required"] == ["bullets"] and not schema["additionalProperties"]
    item = schema["properties"]["bullets"]["items"]
    assert set(item["required"]) == {"text", "risk_ids", "quote"} and not item["additionalProperties"]
    assert item["properties"]["risk_ids"]["items"]["type"] == "integer"
    brief = update["ai_checks"]["risks"]
    assert len(brief["bullets"]) == 1 and brief["dropped"] == ["quote not found"]
    detail = entries(rig, AuditAction.MODEL_CALL)[0].detail
    assert detail["accepted"] == detail["dropped"] == 1


@pytest.mark.parametrize("kind", ["timeout", "429", "http", "envelope", "empty"])
def test_ai_failure_narrator(rig, monkeypatch, kind):
    """The existing narrator also records provider and empty-answer failures once at the audit boundary."""
    rig.rt.settings = rig.rt.settings.model_copy(update={"ai_risks": False})
    rig.rt._narrator = None
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: response(kind, VALID))
    update = make_nodes(rig.rt)["narrate"](rig.values())
    assert update["narrative"] is None and "ai_checks" not in update
    calls = entries(rig, AuditAction.MODEL_CALL)
    assert len(calls) == 1 and calls[0].detail["status"] == "failed"
    assert calls[0].detail["reason"] and calls[0].subject == "narrator"


def test_no_untrusted_error_text_in_audit(rig, monkeypatch):
    fake = httpx.Response(429, json={"error": {"type": "untrusted text\nsecond line"}})
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: fake)
    make_nodes(rig.rt)["narrate"](rig.values())
    assert entries(rig, AuditAction.MODEL_CALL)[0].detail["reason"] == "Groq answered HTTP 429"


@pytest.mark.parametrize("claim", [
    "Losing a key customer could reduce revenue and threaten the ability to service debt.",
    "Losing a key customer could reduce revenue and weaken cash flow.",
    "Losing a key customer could squeeze margins and make borrowing repayment harder.",
    "Losing a key customer could delay the rollout of a new coating line.",
])
def test_unstated_financial_claim_is_dropped(result, claim):
    _, evidence = risk_inputs(result)
    brief = check_risks([{**BULLET, "text": claim}], evidence, set())
    assert not brief.bullets
    assert brief.dropped == ("unsupported claim",)


def test_consequence_the_risk_states_is_kept(result):
    _, evidence = risk_inputs(result)
    text = "Losing one of the few customers behind a large share of revenue could cut sales sharply."
    brief = check_risks([{**BULLET, "text": text}], evidence, set())
    assert [b.text for b in brief.bullets] == [text]


def test_a_risk_already_covered_gets_no_second_bullet(result):
    _, evidence = risk_inputs(result)
    second = next(i for i in evidence if i != 1)
    pair = {"text": "Both risks together could hurt sales.", "risk_ids": [1, second], "quote": BULLET["quote"]}
    alone = {**BULLET, "text": "Losing a customer could hurt sales."}
    brief = check_risks([alone, pair, BULLET], evidence, set())
    assert [b.text for b in brief.bullets] == [pair["text"]]
    assert brief.dropped == ("repeats a risk already covered", "repeats a risk already covered")
