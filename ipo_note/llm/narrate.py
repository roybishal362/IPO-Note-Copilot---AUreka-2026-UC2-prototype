"""The narrator writes a short summary of the issue, from public facts only.

Guards, in order:

1. the model gateway approves the call (kill switch, role, price, document classes, protected values, caps);
2. only facts read from PUBLIC documents, and engine figures worked out from those alone, go into the prompt;
3. every figure in the answer must appear among the figures of those facts, as written; one that does not rejects
   the whole draft, which is never used in part;
4. the answer is checked again for protected values, and for advice, which is the committee's to give;
5. the note tags the draft AI and says which model wrote it and how many figures were checked.

A refused, failed or rejected draft leaves the note as it was: the issuer's own words, quoted and cited.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ipo_note.config.loader import ProfileConfig
from ipo_note.config.models import ModelRole
from ipo_note.extract.rhp_narrative import clip
from ipo_note.guard.router import ModelCallRefused, ModelGateway, ModelInput, SpendMeter
from ipo_note.llm.groq import GroqClient, ProviderError
from ipo_note.llm.types import Narrative
from ipo_note.pipeline import RunResult
from ipo_note.records import BuildClass, now_ist
from ipo_note.render.note import crore, number, rupees
from ipo_note.settings import LLMMode, Settings
from ipo_note.verify.facts import concept_of

SYSTEM = (
    "You draft one paragraph for a bank's investment-committee note on an IPO. Use only the facts given. "
    "Copy every figure exactly as it is written in the facts: never compute, round, convert or add a figure, year or "
    "percentage that is not in them. Do not give advice or a view on whether to invest; the committee decides. "
    "Write 80 to 130 words of plain prose, no lists, no headings."
)
_FIGURE = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")
_ADVICE = re.compile(r"\b(recommend\w*|we advise|should (?:invest|subscribe|apply|bid)|attractive investment)\b",
                     re.IGNORECASE)
_TEXT_FACTS = (("Company", "rhp.company_name", 200), ("Promoters", "rhp.promoters", 300),
               ("Book running lead managers", "issue.brlms", 300), ("Listing", "rhp.listing_exchanges", 200),
               ("Objects of the offer", "rhp.objects", 500))
MIN_FACTS = 4
# Models often write non-breaking hyphens (U+2010, U+2011); the note keeps plain ones so a search for "post-issue"
# finds the line. Non-breaking spaces need nothing: str.split() already treats them as spaces.
_PLAIN = str.maketrans({"\u2010": "-", "\u2011": "-"})


@dataclass(frozen=True)
class NarrateOutcome:
    narrative: Narrative | None
    status: str  # drafted | reused | not_used | refused | rejected | failed
    reason: str
    model_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    unsupported: tuple[str, ...] = ()
    reasoning_tokens: int | None = None

    @property
    def called(self) -> bool:
        return self.status in ("drafted", "rejected") or (self.status == "failed" and self.model_id is not None)

    def timeline(self) -> str:
        if self.narrative is not None:
            how = "reused (the facts have not changed)" if self.status == "reused" else "drafted"
            return (f"Summary {how} by {self.narrative.model_id} from public facts; all "
                    f"{self.narrative.figures_checked} figures in it match those facts")
        quoted = "The note's sections are the issuer's own words, quoted and cited"
        if self.status == "rejected":
            return f"The model's draft was rejected: {self.reason}. {quoted}"
        return f"No model text: {self.reason}. {quoted}"


def figures(text: str) -> set[str]:
    """The figures in a text, written the same way whatever the commas or the leading and trailing zeros:
    1,000.00 -> 1000, 06-Nov -> 6, 0.50 -> 0.5. A draft that writes "6 November" for "06-Nov" is not rejected."""
    out: set[str] = set()
    for match in _FIGURE.finditer(text):
        whole, _, part = match.group().replace(",", "").partition(".")
        whole, part = whole.lstrip("0") or "0", part.rstrip("0")
        out.add(f"{whole}.{part}" if part else whole)
    return out


def public_facts(result: RunResult) -> list[ModelInput]:
    """The facts a model may see: read from PUBLIC documents only, written as the note writes them."""
    facts = result.facts
    items: list[ModelInput] = []

    def chosen(key: str) -> tuple[str, Any] | None:
        fact = facts.get(concept_of(key))
        if fact is None or not fact.usable or fact.chosen is None:
            return None
        if fact.chosen.record.build_class is not BuildClass.PUBLIC:
            return None
        return fact.chosen.doc_id, fact.value

    def add(label: str, key: str, render: Any) -> None:
        found = chosen(key)
        if found is not None and found[1] not in (None, ""):
            items.append(ModelInput(found[0], BuildClass.PUBLIC, f"{label}: {render(found[1])}"))

    for label, key, limit in _TEXT_FACTS:
        add(label, key, lambda v, limit=limit: clip(str(v).strip(), limit))
    business = [(k, f) for k, f in facts.by_row("rhp.business_overview").items()
                if f.usable and f.chosen is not None and f.chosen.record.build_class is BuildClass.PUBLIC]
    if business:  # the first paragraph, in the document's own order
        _, fact = min(business, key=lambda kf: (0, int(kf[0]), "") if kf[0].isdigit() else (1, 0, kf[0]))
        items.append(ModelInput(fact.chosen.doc_id, BuildClass.PUBLIC,  # type: ignore[union-attr]
                                f"Business, in the offer document's words: {clip(str(fact.value).strip(), 700)}"))
    add("Face value per share", "issue.face_value", rupees)
    add("Bid lot", "issue.lot_size", lambda v: f"{number(v)} shares")
    add("Fresh issue", "issue.fresh_issue_shares", lambda v: f"{number(v)} equity shares")
    add("Offer for sale", "issue.ofs_shares", lambda v: f"{number(v)} equity shares")
    low, high = chosen("issue.price_band_low"), chosen("issue.price_band_high")
    if low and high:
        band = f"Price band: {rupees(low[1])} to {rupees(high[1])} per share"
        items.append(ModelInput(high[0], BuildClass.PUBLIC, band))
        # worked out by the engine from the public price band and share counts alone
        for label, metric in (("Issue size at the upper end of the band", "issue.size@cap"),
                              ("Post-issue market capitalisation at the upper end", "valuation.market_cap@cap")):
            value = result.calc.value(metric)
            if value is not None:
                items.append(ModelInput(high[0], BuildClass.PUBLIC, f"{label}: {crore(value)}"))
    return items


def facts_sha(inputs: list[ModelInput]) -> str:
    return hashlib.sha256("\n".join(f"{i.doc_id}|{i.text}" for i in inputs).encode("utf-8")).hexdigest()


def narrate(result: RunResult, *, gateway: ModelGateway, client: GroqClient | None,
            previous: Mapping[str, Any] | None = None, why_no_client: str = "no model client on this machine"
            ) -> NarrateOutcome:
    inputs = public_facts(result)
    if len(inputs) < MIN_FACTS:
        return NarrateOutcome(None, "not_used", f"only {len(inputs)} public facts were found, too few to summarise")
    sha = facts_sha(inputs)
    if previous and previous.get("facts_sha256") == sha:
        return NarrateOutcome(Narrative(**previous), "reused", "the facts have not changed")
    try:
        approval = gateway.approve(ModelRole.NARRATOR, inputs, instructions=SYSTEM)
    except ModelCallRefused as exc:
        return NarrateOutcome(None, "refused", str(exc))
    if client is None:
        return NarrateOutcome(None, "not_used", why_no_client)
    user = "Facts:\n" + "\n".join(f"- {i.text}" for i in inputs)
    try:
        answer = client.complete(model_id=approval.model_id, system=SYSTEM, user=user, max_tokens=min(1500, approval.max_tokens))
    except ProviderError as exc:
        return NarrateOutcome(None, "failed", str(exc), approval.model_id)
    gateway.record(approval, answer.input_tokens, answer.output_tokens)
    spent = {"model_id": approval.model_id, "input_tokens": answer.input_tokens, "output_tokens": answer.output_tokens,
             "reasoning_tokens": answer.reasoning_tokens}
    text = " ".join(answer.text.translate(_PLAIN).split())
    allowed = set().union(*(figures(i.text) for i in inputs))
    unsupported = tuple(sorted(figures(text) - allowed))
    words = len(text.split())
    if not text:
        return NarrateOutcome(None, "rejected", "the answer was empty", **spent)
    if unsupported:
        return NarrateOutcome(None, "rejected", f"{len(unsupported)} figure(s) are not in the facts",
                              unsupported=unsupported, **spent)
    if gateway.canary_hits(text):
        return NarrateOutcome(None, "rejected", "the answer contains a protected value", **spent)
    if _ADVICE.search(text):
        return NarrateOutcome(None, "rejected", "the answer gives advice, which is the committee's to give", **spent)
    if words > 180:
        return NarrateOutcome(None, "rejected", f"the answer is {words} words, longer than a summary", **spent)
    narrative = Narrative(text=text, model_id=approval.model_id, facts_sha256=sha, figures_checked=len(figures(text)),
                          at=now_ist().isoformat(timespec="seconds"))
    return NarrateOutcome(narrative, "drafted", "drafted from public facts", **spent)


def default_narrate(settings: Settings, profile: ProfileConfig, spend_file: Path, result: RunResult, run_id: str,
                    previous: Mapping[str, Any] | None) -> NarrateOutcome:
    """The narrate step as configured on this machine: Groq when the environment selects it and a key is set."""
    gateway = ModelGateway(profile, settings, SpendMeter(spend_file), run_id=run_id)
    mode = profile.effective_llm_mode(settings)
    client: GroqClient | None = None
    why = "no model client on this machine"
    if mode is LLMMode.GROQ:
        if settings.groq_api_key:
            client = GroqClient(settings.groq_api_key)
        else:
            why = "GROQ_API_KEY is not set on this machine"
    elif mode is LLMMode.BEDROCK:
        why = "Amazon Bedrock is the bank's production path; its client is not part of this build"
    return narrate(result, gateway=gateway, client=client, previous=previous, why_no_client=why)
