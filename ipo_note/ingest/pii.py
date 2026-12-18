"""Personal-data detection and masking for logs, traces and public artefacts.

Patterns: e-mail, Indian mobile and landline numbers, PAN and Aadhaar. Aadhaar candidates must pass the
Verhoeff checksum, which removes most false positives from ordinary 12-digit numbers in filings.
"""

from __future__ import annotations

import re
from collections import Counter

EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE = re.compile(
    # A mobile number (optionally +91), or a landline that carries a +91 or trunk-0 prefix. Bare digit
    # groups are not treated as phones: filings are full of them.
    # A full stop ends a sentence unless a digit follows it (then it is a decimal point).
    r"(?<![\w/,])(?<!\d\.)(?:(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}|(?:\+91[\s-]?|0)\d{2,4}[\s-]\d{3,4}[\s-]?\d{4})(?![\w/,]|\.\d)"
)
PAN = re.compile(r"\b[A-Z]{3}[PCHFATBLJG][A-Z]\d{4}[A-Z]\b")
AADHAAR = re.compile(r"(?<![\d,])(?<!\d\.)([2-9]\d{3})[\s-]?(\d{4})[\s-]?(\d{4})(?![\d,]|\.\d)")


def _looks_like_years(groups: tuple[str, ...]) -> bool:
    return all(1900 <= int(g) <= 2100 for g in groups)

_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def verhoeff_valid(number: str) -> bool:
    check = 0
    for i, digit in enumerate(reversed(number)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[i % 8][int(digit)]]
    return check == 0


def _aadhaar_matches(text: str) -> list[re.Match[str]]:
    """Twelve digits that pass Verhoeff and are not a run of years such as '2026 2025 2024'."""
    return [
        m
        for m in AADHAAR.finditer(text)
        if not _looks_like_years(m.groups()) and verhoeff_valid("".join(m.groups()))
    ]


def scan(text: str) -> dict[str, int]:
    """Counts by kind; the values themselves are never returned or logged."""
    counts: Counter[str] = Counter()
    counts["email"] = len(EMAIL.findall(text))
    counts["pan"] = len(PAN.findall(text))
    counts["aadhaar"] = len(_aadhaar_matches(text))
    counts["phone"] = len(PHONE.findall(EMAIL.sub(" ", text)))
    return {kind: n for kind, n in counts.items() if n}


def mask(text: str) -> str:
    """Replace personal data with typed placeholders, keeping the rest of the text readable."""
    text = EMAIL.sub("[email]", text)
    text = PAN.sub("[pan]", text)
    for match in sorted(_aadhaar_matches(text), key=lambda m: m.start(), reverse=True):
        text = text[: match.start()] + "[aadhaar]" + text[match.end() :]
    text = PHONE.sub("[phone]", text)
    return text
