"""Model gateway: the only path from this product to a language model.

Before any call it checks, in order:

1. the kill switch (LLM-off from the environment or run.yaml);
2. that the role is configured with a model id and a price (spend that cannot be metered is refused);
3. that every input carries a document class the role may see (restricted, governance and unknown never);
4. the prompt text against canary strings and the profile's own bank figures (defence in depth);
5. the call, token and spend caps (per role, per run, per day, and a hard stop).

After a call, ``record`` meters the tokens actually used. Spend is kept in an append-only JSON-lines file
in the private logs folder, so daily caps and the hard stop survive restarts.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from ipo_note.config.loader import ProfileConfig
from ipo_note.config.models import NEVER_TO_MODEL, ModelRole
from ipo_note.parse.numbers import Unit, format_indian, rupees_to
from ipo_note.records import BuildClass, now_ist
from ipo_note.settings import LLMMode, Settings

MILLION = Decimal(1_000_000)


class ModelCallRefused(RuntimeError):
    def __init__(self, reason: str, code: str) -> None:
        super().__init__(reason)
        self.code = code


@dataclass(frozen=True)
class ModelInput:
    """A piece of content for a prompt, with the class of the document it came from."""

    doc_id: str
    build_class: BuildClass
    text: str


@dataclass(frozen=True)
class Approval:
    role: ModelRole
    model_id: str
    max_tokens: int


@dataclass(frozen=True)
class SpendEntry:
    at: str
    run_id: str
    role: str
    model_id: str
    input_tokens: int
    output_tokens: int
    usd: str


class SpendMeter:
    """Append-only spend log. Totals are recomputed from the file, never cached across processes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def entries(self) -> list[SpendEntry]:
        if not self.path.is_file():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(SpendEntry(**json.loads(line)))
        return out

    def append(self, entry: SpendEntry) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry.__dict__, ensure_ascii=False) + "\n")

    def totals(self, *, run_id: str | None = None, day: date | None = None, role: str | None = None) -> dict[str, Decimal | int]:
        calls = tokens_in = tokens_out = 0
        usd = Decimal(0)
        for e in self.entries():
            if run_id is not None and e.run_id != run_id:
                continue
            if day is not None and e.at[:10] != day.isoformat():
                continue
            if role is not None and e.role != role:
                continue
            calls += 1
            tokens_in += e.input_tokens
            tokens_out += e.output_tokens
            usd += Decimal(e.usd)
        return {"calls": calls, "input_tokens": tokens_in, "output_tokens": tokens_out, "usd": usd}


def bank_value_canaries(profile: ProfileConfig) -> list[str]:
    """Formats of the profile's own treasury figures that must never appear in a prompt."""
    bank = profile.bank
    amounts = [bank.net_worth, bank.paid_up_capital_and_reserves, bank.capital_funds,
               bank.exposure.mainboard_ipo_outstanding, bank.exposure.sme_ipo_outstanding,
               bank.exposure.direct_capital_market, bank.exposure.capital_market_all_forms]
    if bank.bank_paid_up_capital is not None:
        amounts.append(bank.bank_paid_up_capital)
    out: set[str] = set()
    for rupees in amounts:
        crore = rupees_to(rupees, Unit.CRORE)
        for text in (format_indian(crore, 2), f"{crore:.2f}"):
            if len(text) >= 7:  # short figures would collide with ordinary document numbers
                out.add(text)
    return sorted(out)


def _canary_pattern(canary: str) -> re.Pattern[str]:
    escaped = re.escape(canary)
    if re.fullmatch(r"[\d,.]+", canary):
        return re.compile(rf"(?<![\d.]){escaped}(?![\d])")
    return re.compile(escaped, re.IGNORECASE)


class ModelGateway:
    def __init__(
        self,
        profile: ProfileConfig,
        settings: Settings,
        meter: SpendMeter,
        *,
        run_id: str,
        extra_canaries: Iterable[str] = (),
    ) -> None:
        self.profile = profile
        self.settings = settings
        self.meter = meter
        self.run_id = run_id
        canaries = sorted(set(extra_canaries) | set(bank_value_canaries(profile)))
        self._canaries = [(c, _canary_pattern(c)) for c in canaries]

    # ------------------------------------------------------------------------------------------ checks

    def approve(self, role: ModelRole, inputs: Sequence[ModelInput], *, instructions: str = "") -> Approval:
        """Raise ModelCallRefused unless the call is allowed. Instructions are our own prompt text."""
        if self.profile.effective_llm_mode(self.settings) is LLMMode.OFF:
            raise ModelCallRefused("LLM-off mode is active (kill switch); the step falls back to code or the reviewer", "llm_off")
        config = self.profile.run.role(role)
        if config is None:
            raise ModelCallRefused(f"model role '{role.value}' has no model configured", "role_not_configured")
        model_id = config.model_id or ""
        if model_id not in self.profile.run.budget.prices:
            raise ModelCallRefused(f"no price is recorded for {model_id}, so its spend could not be metered", "no_price")
        if not inputs:
            raise ModelCallRefused("a model call needs at least one classified input", "no_inputs")
        for item in inputs:
            if item.build_class in NEVER_TO_MODEL or item.build_class not in config.allowed_classes:
                raise ModelCallRefused(
                    f"document {item.doc_id} is class '{item.build_class.value}', which role '{role.value}' may not see",
                    "class_not_allowed",
                )
        hits = self.canary_hits(instructions, *(i.text for i in inputs))
        if hits:
            raise ModelCallRefused(f"prompt contains {len(hits)} protected value(s); call blocked", "canary_in_prompt")
        self._check_budget(role, config.max_calls_per_run)
        return Approval(role=role, model_id=model_id, max_tokens=config.max_tokens)

    def canary_hits(self, *texts: str) -> list[str]:
        joined = "\n".join(texts)
        return [canary for canary, pattern in self._canaries if pattern.search(joined)]

    def _check_budget(self, role: ModelRole, role_cap: int) -> None:
        budget = self.profile.run.budget
        run = self.meter.totals(run_id=self.run_id)
        if run["calls"] >= budget.max_calls_per_run:
            raise ModelCallRefused(f"run call cap reached ({budget.max_calls_per_run})", "run_call_cap")
        if run["input_tokens"] >= budget.max_input_tokens_per_run or run["output_tokens"] >= budget.max_output_tokens_per_run:
            raise ModelCallRefused("run token cap reached", "run_token_cap")
        role_calls = self.meter.totals(run_id=self.run_id, role=role.value)["calls"]
        if role_calls >= role_cap:
            raise ModelCallRefused(f"role '{role.value}' call cap reached ({role_cap})", "role_call_cap")
        today = self.meter.totals(day=now_ist().date())["usd"]
        if today >= budget.daily_usd_cap:
            raise ModelCallRefused(f"daily spend cap reached (USD {budget.daily_usd_cap})", "daily_cap")
        total = self.meter.totals()["usd"]
        if total >= budget.hard_stop_usd:
            raise ModelCallRefused(f"hard spend stop reached (USD {budget.hard_stop_usd})", "hard_stop")

    # ------------------------------------------------------------------------------------------ metering

    def cost(self, model_id: str, input_tokens: int, output_tokens: int) -> Decimal:
        price = self.profile.run.budget.prices[model_id]
        return (Decimal(input_tokens) * price.input_per_million_usd + Decimal(output_tokens) * price.output_per_million_usd) / MILLION

    def record(self, approval: Approval, input_tokens: int, output_tokens: int) -> SpendEntry:
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("token counts cannot be negative")
        entry = SpendEntry(
            at=now_ist().isoformat(timespec="seconds"),
            run_id=self.run_id,
            role=approval.role.value,
            model_id=approval.model_id,
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
            usd=str(self.cost(approval.model_id, input_tokens, output_tokens).quantize(Decimal("0.000001"))),
        )
        self.meter.append(entry)
        return entry
