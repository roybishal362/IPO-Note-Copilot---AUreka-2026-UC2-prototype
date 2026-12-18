"""The narrate step: a model's summary is used only when every figure in it is among the public facts it was given.

No test calls a real provider: the client is a stub, or Groq's client with httpx's mock transport.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from calc_fixtures import CR
from docx import Document
from test_pipeline import demo_documents, request

from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import load_profile
from ipo_note.guard.router import ModelGateway, ModelInput, SpendMeter
from ipo_note.llm import narrate as nar
from ipo_note.llm.groq import URL, Completion, GroqClient, ProviderError
from ipo_note.pipeline import assemble
from ipo_note.records import BuildClass
from ipo_note.render.note import build_note
from ipo_note.settings import LLMMode, load_settings

FAKE_KEY = "test-key-not-a-real-one"
FACTS = [
    ModelInput("RHP-1", BuildClass.PUBLIC, "Company: Example Optics Limited"),
    ModelInput("RHP-1", BuildClass.PUBLIC, "Price band: ₹100 to ₹105 per share"),
    ModelInput("RHP-1", BuildClass.PUBLIC, "Bid lot: 142 shares"),
    ModelInput("RHP-1", BuildClass.PUBLIC, "Issue size at the upper end of the band: ₹1,234.50 crore"),
]


class StubClient:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def complete(self, *, model_id: str, system: str, user: str, max_tokens: int) -> Completion:
        self.calls += 1
        assert "Example Optics" in user and "never compute" in system
        return Completion(self.text, 900, 120, model_id)


def _settings(tmp_path: Path, mode: str = "groq"):
    return load_settings({"IPO_NOTE_PROFILE": "demo", "IPO_NOTE_LLM_MODE": mode, "GROQ_API_KEY": FAKE_KEY},
                         dotenv_path=tmp_path / "none")


def _gateway(tmp_path: Path, mode: str = "groq") -> ModelGateway:
    settings = _settings(tmp_path, mode)
    return ModelGateway(load_profile(settings), settings, SpendMeter(tmp_path / "spend.jsonl"), run_id="RUN-test")


@pytest.fixture
def facts(monkeypatch):
    monkeypatch.setattr(nar, "public_facts", lambda result: list(FACTS))


def test_figures_are_compared_whatever_the_commas_or_trailing_zeros():
    assert nar.figures("₹1,234.50 crore, 1,23,45,678 shares, ₹105.00 and 142") == {"1234.5", "12345678", "105", "142"}


def test_figures_are_compared_whatever_the_leading_zeros_so_a_reworded_date_still_matches():
    assert nar.figures("listing on 06-Nov-2026, 0.50% fee, 100 and 000") == {"6", "2026", "0.5", "100", "0"}
    assert nar.figures("6 November 2026") <= nar.figures("listing on 06-Nov-2026")


def test_a_draft_whose_figures_are_all_in_the_facts_is_used_and_metered(tmp_path, facts):
    client = StubClient("Example Optics Limited offers shares at ₹100 to ₹105 each, in lots of 142; the issue comes "
                        "to ₹1,234.50 crore at the upper end of the band.")
    gateway = _gateway(tmp_path)
    out = nar.narrate(None, gateway=gateway, client=client)  # type: ignore[arg-type]
    assert out.status == "drafted" and out.narrative is not None
    assert out.narrative.figures_checked == 4 and out.narrative.model_id == "openai/gpt-oss-120b"
    assert gateway.meter.totals(run_id="RUN-test")["calls"] == 1
    assert "all 4 figures" in out.timeline()


def test_a_drafts_non_breaking_hyphens_and_spaces_become_plain_so_the_note_can_be_searched(tmp_path, facts):
    client = StubClient("Example Optics Limited\u2019s post\u2011issue offer: lots of\u00a0142 at \u20b9100 to \u20b9105.")
    out = nar.narrate(None, gateway=_gateway(tmp_path), client=client)  # type: ignore[arg-type]
    assert out.narrative is not None
    assert out.narrative.text == "Example Optics Limited\u2019s post-issue offer: lots of 142 at \u20b9100 to \u20b9105."


@pytest.mark.parametrize("text, reason", [
    ("Example Optics Limited raises ₹1,300 crore at ₹105 a share.", "not in the facts"),
    ("Example Optics Limited is priced at ₹100 to ₹105; we recommend subscribing.", "advice"),
    ("", "empty"),
])
def test_a_draft_with_a_figure_not_in_the_facts_or_with_advice_is_rejected_whole(tmp_path, facts, text, reason):
    out = nar.narrate(None, gateway=_gateway(tmp_path), client=StubClient(text))  # type: ignore[arg-type]
    assert out.status == "rejected" and out.narrative is None and reason in out.reason
    assert out.called  # the call was made, so the trail records it


def test_an_invented_figure_is_named_in_the_outcome(tmp_path, facts):
    out = nar.narrate(None, gateway=_gateway(tmp_path),  # type: ignore[arg-type]
                      client=StubClient("Example Optics Limited raises ₹1,300 crore at ₹105 a share in FY2027."))
    assert out.unsupported == ("1300", "2027")


def test_the_kill_switch_stops_the_call_before_the_client_is_touched(tmp_path, facts):
    client = StubClient("unused")
    out = nar.narrate(None, gateway=_gateway(tmp_path, "off"), client=client)  # type: ignore[arg-type]
    assert out.status == "refused" and "kill switch" in out.reason and client.calls == 0 and not out.called


def test_the_same_facts_reuse_the_draft_without_a_second_call(tmp_path, facts):
    client = StubClient("Example Optics Limited: price band ₹100 to ₹105 per share, bid lot 142 shares.")
    first = nar.narrate(None, gateway=_gateway(tmp_path), client=client)  # type: ignore[arg-type]
    again = nar.narrate(None, gateway=_gateway(tmp_path), client=client,  # type: ignore[arg-type]
                        previous=first.narrative.__dict__)  # type: ignore[union-attr]
    assert again.status == "reused" and again.narrative == first.narrative and client.calls == 1


def test_only_facts_from_public_documents_reach_the_prompt():
    settings = load_settings({"IPO_NOTE_PROFILE": "demo"}, dotenv_path=Path("none"))
    reviewer = ReviewerInputs(application_amount=10 * CR)
    result = assemble(demo_documents(), load_profile(settings), request(reviewer=reviewer))
    inputs = nar.public_facts(result)
    assert len(inputs) >= nar.MIN_FACTS
    assert all(i.build_class is BuildClass.PUBLIC for i in inputs)
    for key in ("rhp.company_name", "issue.price_band_high"):
        fact = result.facts.get(key)
        if fact is not None and fact.chosen is not None and fact.chosen.record.build_class is not BuildClass.PUBLIC:
            pytest.fail(f"{key} is not public in the demo pack")
    # the note shows a checked draft with the AI label, and nothing when there is none
    text = "Example Optics Limited is the issuer."
    drafted = replace(result, narrative=nar.Narrative(text, "openai/gpt-oss-120b", "0" * 64, 0, "2026-12-18T10:00:00"))
    doc = build_note(drafted)
    body = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert text in body and "Drafted by openai/gpt-oss-120b" in body
    # the annex says the same thing as the table: never "no model wrote anything" beside a paragraph a model wrote
    annex = "\n".join(p.text for p in doc.paragraphs)
    assert "drafted by a language model" in annex and "No language model has written" not in annex
    plain_doc = build_note(result)
    plain = "\n".join(c.text for t in plain_doc.tables for r in t.rows for c in r.cells)
    assert "In brief" not in plain
    assert "No language model has written" in "\n".join(p.text for p in plain_doc.paragraphs)


def test_the_groq_client_sends_the_key_only_in_the_header_and_reads_the_usage():
    seen: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"model": "openai/gpt-oss-120b",
                                         "usage": {"prompt_tokens": 50, "completion_tokens": 9},
                                         "choices": [{"message": {"content": " A summary. "}}]})

    client = GroqClient(FAKE_KEY, http=httpx.Client(transport=httpx.MockTransport(handler)))
    out = client.complete(model_id="openai/gpt-oss-120b", system="s", user="u", max_tokens=100)
    assert out == Completion("A summary.", 50, 9, "openai/gpt-oss-120b")
    assert seen["auth"] == f"Bearer {FAKE_KEY}" and FAKE_KEY not in json.dumps(seen["body"])
    assert seen["body"]["temperature"] == 0 and seen["body"]["max_completion_tokens"] == 100
    assert FAKE_KEY not in repr(client)


@pytest.mark.parametrize("response", [
    httpx.Response(401, json={"error": {"type": "invalid_request_error", "message": f"bad key {FAKE_KEY}"}}),
    httpx.Response(429, text="slow down"),
    httpx.Response(200, json={"choices": []}),
])
def test_provider_errors_never_carry_the_key_or_the_providers_message(response):
    client = GroqClient(FAKE_KEY, http=httpx.Client(transport=httpx.MockTransport(lambda req: response)))
    with pytest.raises(ProviderError) as err:
        client.complete(model_id="m", system="s", user="u", max_tokens=10)
    assert FAKE_KEY not in str(err.value) and "bad key" not in str(err.value)
    assert URL  # the one endpoint the client knows


def test_the_environment_picks_the_provider_and_the_key_is_never_printed(tmp_path):
    settings = _settings(tmp_path)
    assert load_profile(settings).effective_llm_mode(settings) is LLMMode.GROQ
    assert FAKE_KEY not in repr(settings) and FAKE_KEY not in str(settings)
    off = load_settings({"IPO_NOTE_PROFILE": "demo"}, dotenv_path=tmp_path / "none")
    assert load_profile(off).effective_llm_mode(off) is LLMMode.OFF  # off unless the environment says otherwise
