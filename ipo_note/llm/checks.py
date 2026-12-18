"""One checked JSON call for an optional step. Provider failures leave no draft behind."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ipo_note.config.loader import ProfileConfig
from ipo_note.config.models import ModelRole
from ipo_note.guard.router import ModelCallRefused, ModelGateway, ModelInput, SpendMeter
from ipo_note.ingest.pii import scan
from ipo_note.llm.groq import GroqClient, ProviderError
from ipo_note.llm.narrate import _PLAIN
from ipo_note.parse.pdf_text import squash
from ipo_note.settings import LLMMode, Settings

_QUOTES = str.maketrans("‘’“”–—", "''\"\"--")


def strict_object(properties: dict[str, Any]) -> dict[str, Any]:
    """Require every named property and disallow extra keys in a structured response."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def normalized(text: str) -> str:
    """Use the PDF reader's quote comparison, allowing typographic punctuation."""
    return squash(text.translate(_PLAIN).translate(_QUOTES))


def clean(value: object, limit: int = 400) -> str:
    """Bound text before it enters a checkpoint, XML output or the review screen."""
    if not isinstance(value, str) or len(value) > limit:
        return ""
    text = " ".join(value.translate(_PLAIN).split())
    if not text.isprintable() or scan(text):
        return ""
    return text


def enabled(settings: Settings, profile: ProfileConfig) -> bool:
    return profile.effective_llm_mode(settings) is LLMMode.GROQ and bool(settings.groq_api_key)


def checked_call[T](*, settings: Settings, profile: ProfileConfig, spend_file: Path, run_id: str,
                    role: ModelRole, system: str, inputs: list[ModelInput], key: str, cap: int,
                    validate: Callable[[list[Any]], T], schema: dict[str, Any], schema_name: str
                    ) -> tuple[T | None, dict[str, object]]:
    """Return the accepted record and scalar audit detail. A refusal makes no provider call."""
    if not inputs or not enabled(settings, profile):
        return None, {}
    gateway = ModelGateway(profile, settings, SpendMeter(spend_file), run_id=run_id)
    try:
        instructions = system + "\n" + json.dumps(schema)
        approval = gateway.approve(role, inputs, instructions=instructions)
    except ModelCallRefused:
        return None, {}
    detail: dict[str, object] = {"role": role.value, "model_id": approval.model_id, "status": "failed",
                                 "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": None}
    try:
        client = GroqClient(settings.groq_api_key or "", timeout=12.0)
        answer = client.complete(model_id=approval.model_id, system=system, user="\n".join(i.text for i in inputs),
                                 max_tokens=min(cap, approval.max_tokens), schema=schema, schema_name=schema_name)
        detail.update(input_tokens=answer.input_tokens, output_tokens=answer.output_tokens,
                      reasoning_tokens=answer.reasoning_tokens)
        gateway.record(approval, answer.input_tokens, answer.output_tokens)
        if not answer.text.strip():
            return None, dict(detail, reason="empty answer")
        if gateway.canary_hits(answer.text):
            return None, dict(detail, reason="protected value in answer")
        obj = json.loads(answer.text)
        if role is ModelRole.SECOND_READER and isinstance(obj, dict) and isinstance(obj.get(key), dict):
            obj[key] = [dict(item, field=field) for field, item in obj[key].items() if isinstance(item, dict)]
        if not isinstance(obj, dict) or not isinstance(obj.get(key), list) or not obj[key]:
            return None, dict(detail, reason="missing or empty list")
        checked = validate(obj[key])
    except ProviderError as exc:
        return None, dict(detail, reason=str(exc))
    except json.JSONDecodeError:
        return None, dict(detail, reason="bad JSON")
    except Exception as exc:  # the optional step never exposes the response or interrupts a review
        return None, dict(detail, reason=f"check failed ({type(exc).__name__})")
    return checked, dict(detail, status="checked", reason="validated against public evidence")
