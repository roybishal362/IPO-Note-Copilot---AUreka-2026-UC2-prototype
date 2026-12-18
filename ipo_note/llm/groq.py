"""Groq's chat-completions endpoint (OpenAI-compatible), called only after the model gateway has approved the call.

The API key comes from the environment (GROQ_API_KEY) and is sent only in the Authorization header. It is never
logged, never put in an error message and never written to the trail. Errors say what failed, never what was sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

URL = "https://api.groq.com/openai/v1/chat/completions"
USER_AGENT = "ipo-note-copilot/0.1"


class ProviderError(RuntimeError):
    """The provider gave no usable answer. The message never carries the key, the prompt or the answer."""


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    model_id: str
    reasoning_tokens: int | None = None  # part of completion_tokens when reported


class GroqClient:
    def __init__(self, api_key: str, *, http: httpx.Client | None = None, timeout: float = 60.0) -> None:
        if not api_key:
            raise ValueError("GROQ_API_KEY is not set")
        self._key = api_key
        self._http = http or httpx.Client(timeout=timeout)

    def __repr__(self) -> str:
        return "GroqClient(key=<hidden>)"

    def complete(self, *, model_id: str, system: str, user: str, max_tokens: int,
                 schema: dict[str, Any] | None = None, schema_name: str = "response") -> Completion:
        body: dict[str, Any] = {
            "model": model_id,
            "temperature": 0,
            "max_completion_tokens": max_tokens,
            "reasoning_effort": "low",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": schema_name, "strict": True, "schema": schema}}
        headers = {"Authorization": f"Bearer {self._key}", "User-Agent": USER_AGENT}
        try:
            response = self._http.post(URL, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Groq could not be reached ({type(exc).__name__})") from None
        if response.status_code != 200:
            kind = _error_type(response)
            raise ProviderError(f"Groq answered HTTP {response.status_code}" + (f" ({kind})" if kind else ""))
        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
            details = usage.get("completion_tokens_details") or {}
            reasoning = details.get("reasoning_tokens")
            tokens_in, tokens_out = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
            if not isinstance(text, str) or min(tokens_in, tokens_out) < 0:
                raise ValueError
            return Completion(text.strip(), tokens_in, tokens_out, str(data.get("model") or model_id),
                              int(reasoning) if reasoning is not None else None)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
            raise ProviderError("Groq's answer was not in the expected shape") from None


def _error_type(response: httpx.Response) -> str | None:
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return None
    value = error.get("type") or error.get("code") if isinstance(error, dict) else None
    if value in ("invalid_request_error", "rate_limit_exceeded", "server_error"):
        return str(value)
    return None
