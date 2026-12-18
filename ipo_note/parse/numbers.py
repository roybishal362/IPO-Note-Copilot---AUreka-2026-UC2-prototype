"""Indian number formats, placeholders and units.

Offer documents mix Indian grouping (85,12,014), western grouping (12,174,046), brackets for negatives,
the ``[●]`` placeholder for values not yet fixed, and captions such as "(₹ in million, except per share data)".
A value that cannot be read is reported as invalid, never guessed, and a placeholder is never zero.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import Enum

_PLACEHOLDER = re.compile(r"^\[\s*[●•∙·◦*]?\s*\]$")
_NULL_TOKENS = {"na", "n.a.", "n.a", "n/a", "nil", "-", "--", "–", "—", "not applicable", "not available", "nm"}
_CURRENCY = re.compile(r"^(?:₹|rs\.?|inr|re\.?|`)\s*", re.IGNORECASE)
_INDIAN = re.compile(r"^\d{1,2}(?:,\d{2})*,\d{3}$")
_WESTERN = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_PLAIN = re.compile(r"^\d+$")


class Kind(str, Enum):
    NUMBER = "number"
    PERCENT = "percent"
    MULTIPLE = "multiple"
    PLACEHOLDER = "placeholder"
    NULL = "null"
    INVALID = "invalid"


@dataclass(frozen=True)
class ParsedNumber:
    raw: str
    kind: Kind
    value: Decimal | None = None
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.kind in (Kind.NUMBER, Kind.PERCENT, Kind.MULTIPLE) and self.value is not None


def parse_number(raw: str) -> ParsedNumber:
    """Parse one numeric token as printed in an Indian filing."""
    text = (raw or "").strip()
    if not text:
        return ParsedNumber(raw=raw, kind=Kind.NULL, note="empty")
    compact = text.replace(" ", "")
    if _PLACEHOLDER.match(compact):
        return ParsedNumber(raw=raw, kind=Kind.PLACEHOLDER, note="value not fixed in the source ([●])")
    if text.lower().rstrip("*").strip() in _NULL_TOKENS:
        return ParsedNumber(raw=raw, kind=Kind.NULL, note=f"source shows {text!r}")

    negative = False
    body = text.replace("−", "-").replace("–", "-").replace("—", "-")
    body = body.rstrip("*").strip()
    if body.startswith("(") and body.endswith(")"):
        negative, body = True, body[1:-1].strip()
    body = _CURRENCY.sub("", body)
    if body.startswith("-"):
        negative, body = True, body[1:].strip()
    body = _CURRENCY.sub("", body)

    kind = Kind.NUMBER
    lowered = body.lower()
    if lowered.endswith("%"):
        kind, body = Kind.PERCENT, body[:-1].strip()
    elif lowered.endswith("times"):
        kind, body = Kind.MULTIPLE, body[: -len("times")].strip()
    elif lowered.endswith("x"):
        kind, body = Kind.MULTIPLE, body[:-1].strip()
    if body.startswith("(") and body.endswith(")"):  # e.g. (12.5)%
        negative, body = True, body[1:-1].strip()

    integer, _, fraction = body.partition(".")
    if fraction and not fraction.isdigit():
        return ParsedNumber(raw=raw, kind=Kind.INVALID, note="bad decimal part")
    if "," in integer:
        if not (_INDIAN.match(integer) or _WESTERN.match(integer)):
            return ParsedNumber(raw=raw, kind=Kind.INVALID, note="inconsistent digit grouping")
        integer = integer.replace(",", "")
    elif integer == "" and fraction:
        integer = "0"
    if not _PLAIN.match(integer):
        return ParsedNumber(raw=raw, kind=Kind.INVALID, note="not a number")
    try:
        value = Decimal(f"{integer}.{fraction}" if fraction else integer)
    except InvalidOperation:  # pragma: no cover - guarded by the regexes above
        return ParsedNumber(raw=raw, kind=Kind.INVALID, note="not a number")
    return ParsedNumber(raw=raw, kind=kind, value=-value if negative else value)


def to_decimal(raw: str) -> Decimal:
    """Strict helper for parsers: raise if the token is not a plain readable number."""
    parsed = parse_number(raw)
    if not parsed.ok:
        raise ValueError(f"not a readable number: {raw!r} ({parsed.kind.value}: {parsed.note})")
    assert parsed.value is not None
    return parsed.value


class Unit(str, Enum):
    RUPEE = "rupee"
    THOUSAND = "thousand"
    LAKH = "lakh"
    MILLION = "million"
    CRORE = "crore"
    BILLION = "billion"

    @property
    def multiplier(self) -> Decimal:
        return {
            Unit.RUPEE: Decimal(1),
            Unit.THOUSAND: Decimal(10) ** 3,
            Unit.LAKH: Decimal(10) ** 5,
            Unit.MILLION: Decimal(10) ** 6,
            Unit.CRORE: Decimal(10) ** 7,
            Unit.BILLION: Decimal(10) ** 9,
        }[self]


_UNIT_WORDS = {
    "million": Unit.MILLION,
    "millions": Unit.MILLION,
    "mn": Unit.MILLION,
    "lakh": Unit.LAKH,
    "lakhs": Unit.LAKH,
    "lac": Unit.LAKH,
    "lacs": Unit.LAKH,
    "crore": Unit.CRORE,
    "crores": Unit.CRORE,
    "cr": Unit.CRORE,
    "billion": Unit.BILLION,
    "bn": Unit.BILLION,
    "thousand": Unit.THOUSAND,
    "thousands": Unit.THOUSAND,
}
_CUR = r"(?:₹|rs\.?|inr|`)"
_WORD = r"(million|millions|mn|lakhs?|lacs?|crores?|cr|billion|bn|thousands?)"
_UNIT_PATTERNS = [
    re.compile(rf"{_CUR}\s*(?:in\s+)?{_WORD}\b", re.IGNORECASE),  # ₹ in million / Rs. lakhs
    re.compile(rf"\bin\s+{_CUR}\s*{_WORD}\b", re.IGNORECASE),  # in ₹ million
    re.compile(rf"\bamounts?\s+(?:are\s+)?in\s+{_WORD}\b", re.IGNORECASE),  # amounts in millions
]
_EXCEPT = re.compile(r"except\s+(?:for\s+)?([^)\n]{3,80})", re.IGNORECASE)


@dataclass(frozen=True)
class UnitCaption:
    unit: Unit
    exceptions: str | None
    matched: str


def detect_unit(caption: str) -> UnitCaption | None:
    """Find the reporting unit in a table caption, keeping any 'except per share data' clause."""
    for pattern in _UNIT_PATTERNS:
        match = pattern.search(caption)
        if match:
            unit = _UNIT_WORDS[match.group(1).lower()]
            exception = _EXCEPT.search(caption[match.start() : match.start() + 160])
            return UnitCaption(
                unit=unit,
                exceptions=exception.group(1).strip() if exception else None,
                matched=match.group(0),
            )
    return None


def to_rupees(value: Decimal, unit: Unit) -> Decimal:
    return value * unit.multiplier


def rupees_to(value: Decimal, unit: Unit) -> Decimal:
    return value / unit.multiplier


def round_half_up(value: Decimal, places: int = 2) -> Decimal:
    """Display and threshold rounding only; calculations always use unrounded values."""
    quantum = Decimal(1).scaleb(-places)
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def format_indian(value: Decimal, places: int = 2) -> str:
    """12345678.9 -> '1,23,45,678.90' (Indian grouping) with HALF_UP rounding."""
    rounded = round_half_up(value, places)
    sign = "-" if rounded < 0 else ""
    text = f"{abs(rounded):.{places}f}" if places else f"{abs(rounded):.0f}"
    integer, _, fraction = text.partition(".")
    if len(integer) > 3:
        head, tail = integer[:-3], integer[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        integer = ",".join(groups + [tail])
    return f"{sign}{integer}.{fraction}" if fraction else f"{sign}{integer}"


def format_crore(rupees: Decimal, places: int = 2) -> str:
    return f"₹{format_indian(rupees_to(rupees, Unit.CRORE), places)} cr"
