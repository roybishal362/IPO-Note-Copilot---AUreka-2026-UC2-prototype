"""Credit ratings as Indian agencies print them, and the policy test on them.

Formats handled (each agency writes the same thing differently):
  CRISIL A-/Stable · [ICRA]A- (Stable) · CARE A-; Stable · IND A-/Stable · BWR A- (Stable)
  ACUITE A- | Stable · IVR A-/Stable Outlook · Provisional CARE A- (CE); Stable
  CARE BBB-; Stable; ISSUER NOT COOPERATING · IND A-/Rating Watch with Negative Implications · CARE BBB+ (RWN)
Traps handled: short-term grades (A1+, A2) are not long-term "A" grades; credit-enhanced (CE) and structured (SO)
ratings describe the support, not the issuer; "issuer not cooperating" ratings rest on limited information;
withdrawn and suspended ratings are not current; a rating watch is not an outlook.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ipo_note.records import ComplianceStatus

LONG_TERM_SCALE = ("AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-",
                   "B+", "B", "B-", "C+", "C", "C-", "D")
SHORT_TERM_SCALE = ("A1+", "A1", "A2+", "A2", "A3+", "A3", "A4+", "A4", "D")

# Abbreviations are matched case-sensitively ("IND" is India Ratings, "Ind AS" is not); full names are not.
_AGENCIES = (
    ("CRISIL", re.compile(r"\b(?:CRISIL|(?i:Crisil))\b")),
    ("ICRA", re.compile(r"\[\s*ICRA\s*\]|\bICRA\b")),
    ("CARE", re.compile(r"\bCARE\b|\b(?i:Care\s*Edge|CARE\s+Ratings)\b")),
    ("India Ratings", re.compile(r"\bIND\b|\b(?i:India\s+Ratings)\b")),
    ("Brickwork", re.compile(r"\bBWR\b|\b(?i:Brickwork)\b")),
    ("Acuite", re.compile(r"\b(?i:Acuit[eé])\b")),
    ("Infomerics", re.compile(r"\bIVR\b|\b(?i:Infomerics)\b")),
)
# A long-term grade is not followed by a digit (A1 is short term) and not glued to letters (CARE, ICRA, BWR).
_LONG = re.compile(r"(?<![A-Za-z0-9])(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|C[+-]?|D)(?![A-Za-z0-9+])")
_SHORT = re.compile(r"(?<![A-Za-z0-9])(A[1-4]\+?)(?![0-9])")
_WATCH = re.compile(r"(?:rating|credit)?\s*watch\s*(?:with\s+)?(negative|positive|developing)|\b([RC]W)([NPD])\b",
                    re.IGNORECASE)
_OUTLOOK = re.compile(r"\b(stable|positive|negative|developing)\b", re.IGNORECASE)
_ACTION = re.compile(r"\b(assigned|reaffirmed|upgraded|downgraded|revised|placed\s+on\s+(?:rating\s+)?watch|"
                     r"withdrawn|suspended)\b", re.IGNORECASE)
_WATCH_CODE = {"N": "negative", "P": "positive", "D": "developing"}


@dataclass(frozen=True)
class ParsedRating:
    raw: str
    agency: str | None
    grade: str | None  # long-term grade
    short_term: str | None
    outlook: str | None
    watch: str | None
    action: str | None
    provisional: bool
    credit_enhanced: bool
    structured: bool
    issuer_not_cooperating: bool
    withdrawn: bool
    suspended: bool

    @property
    def shown(self) -> str:
        parts = [p for p in (self.agency, self.grade or self.short_term) if p]
        text = " ".join(parts)
        if self.outlook:
            text += f"/{self.outlook.capitalize()}"
        if self.watch:
            text += f" (rating watch, {self.watch} implications)"
        return text or self.raw


def _is_word(match: re.Match[str], body: str) -> bool:
    """'A' or 'D' used as an ordinary word ("A long-term rating of ...") is not a grade."""
    return match.group(1) in ("A", "D") and re.match(r"\s+[a-z]", body[match.end():]) is not None


def rank(grade: str) -> int:
    """Position on the long-term scale: 0 is AAA, larger is weaker."""
    return LONG_TERM_SCALE.index(grade)


def at_least(grade: str, minimum: str) -> bool:
    return rank(grade) <= rank(minimum)


def parse_rating(text: str) -> ParsedRating | None:
    """Read one printed rating. None when the text carries no grade at all."""
    raw = " ".join(text.split())
    if not raw:
        return None
    agency = next((name for name, pattern in _AGENCIES if pattern.search(raw)), None)
    body = raw
    for _, pattern in _AGENCIES:  # agency names are never read as grades
        body = pattern.sub(" ", body)
    body = re.sub(r"\(\s*(?:CE|SO)\s*\)", " ", body, flags=re.IGNORECASE)
    long_match = next((m for m in _LONG.finditer(body) if not _is_word(m, body)), None)
    short_match = _SHORT.search(body)
    withdrawn = re.search(r"\bwithdrawn\b", raw, re.IGNORECASE) is not None
    suspended = re.search(r"\bsuspended\b", raw, re.IGNORECASE) is not None
    if long_match is None and short_match is None and not (withdrawn or suspended):
        return None
    watch = None
    w = _WATCH.search(raw)
    if w is not None:
        watch = (w.group(1) or _WATCH_CODE[w.group(3).upper()]).lower()
    outlook_text = _WATCH.sub(" ", raw)
    o = _OUTLOOK.search(outlook_text)
    a = _ACTION.search(raw)
    return ParsedRating(
        raw=raw,
        agency=agency,
        grade=long_match.group(1) if long_match else None,
        short_term=short_match.group(1) if short_match else None,
        outlook=o.group(1).lower() if o else None,
        watch=watch,
        action=re.sub(r"\s+", " ", a.group(1).lower()) if a else None,
        provisional=re.search(r"\bprovisional\b", raw, re.IGNORECASE) is not None,
        credit_enhanced=re.search(r"\(\s*CE\s*\)", raw, re.IGNORECASE) is not None,
        structured=re.search(r"\(\s*SO\s*\)", raw, re.IGNORECASE) is not None,
        issuer_not_cooperating=(re.search(r"issuer\s+not\s+co-?operating", raw, re.IGNORECASE) is not None
                                or re.search(r"\bINC\b", raw) is not None),
        withdrawn=withdrawn,
        suspended=suspended,
    )


def rating_span(line: str) -> tuple[int, int] | None:
    """Where a printed rating starts and ends in a table line: from the agency name (or 'Provisional') to the end,
    less a trailing regulator column ("Long Term Rating Crisil A-/Stable (Reaffirmed) RBI")."""
    starts = [m.start() for _, pattern in _AGENCIES for m in [pattern.search(line)] if m is not None]
    if not starts:
        return None
    start = min(starts)
    provisional = re.search(r"\bProvisional\s+$", line[:start], re.IGNORECASE)
    if provisional is not None:
        start = provisional.start()
    end = len(line)
    regulator = re.search(r"\s+(?:RBI|SEBI|IRDAI|NHB)\s*$", line)
    if regulator is not None and regulator.start() > start:
        end = regulator.start()
    return start, end


def weakest(ratings: list[ParsedRating]) -> ParsedRating | None:
    """The lowest long-term grade among several agencies (a conservative reading)."""
    graded = [r for r in ratings if r.grade is not None]
    if not graded:
        return ratings[0] if ratings else None
    return max(graded, key=lambda r: rank(r.grade or "AAA"))


def assess(rating: ParsedRating | None, minimum: str, outlooks: tuple[str, ...], *, rated_on: date | None,
           as_of: date, max_age_days: int) -> tuple[ComplianceStatus, str]:
    """The policy result for one rating, with the reason in words."""
    allowed = " or ".join(outlooks)
    if rating is None:
        return ComplianceStatus.MANUAL_REVIEW, "no rating found"
    if rating.withdrawn or rating.suspended:
        return ComplianceStatus.MANUAL_REVIEW, f"the rating is {'withdrawn' if rating.withdrawn else 'suspended'}; " \
                                               "there is no current rating to test"
    if rating.grade is None:
        return ComplianceStatus.MANUAL_REVIEW, (f"only a short-term rating ({rating.short_term}) was found; "
                                                "the policy asks for a long-term rating")
    if not at_least(rating.grade, minimum):
        return ComplianceStatus.BREACHED, f"{rating.grade} is below the minimum {minimum}"
    concerns = []
    if rating.issuer_not_cooperating:
        concerns.append("the agency marks the issuer as not cooperating, so the rating rests on limited information")
    if rating.credit_enhanced or rating.structured:
        concerns.append("the rating reflects credit enhancement or structuring, not the issuer's own standing")
    if rating.provisional:
        concerns.append("the rating is provisional")
    if rating.watch in ("negative", "developing"):
        concerns.append(f"the rating is on watch with {rating.watch} implications")
    if rated_on is not None and (as_of - rated_on).days > max_age_days:
        concerns.append(f"the rating is dated {rated_on.isoformat()}, more than {max_age_days} days before "
                        f"{as_of.isoformat()}")
    if rating.outlook is None and rating.watch is None:
        concerns.append("no outlook is stated")
    elif rating.outlook is not None and rating.outlook not in outlooks:
        if rating.outlook == "negative" and rating.grade == minimum:
            return ComplianceStatus.BREACHED, (f"{rating.grade} with a negative outlook: at the minimum grade and the "
                                               f"policy asks for a {allowed} outlook")
        concerns.append(f"the outlook is {rating.outlook}; the policy asks for a {allowed} outlook "
                        f"(the grade {rating.grade} is {'above' if rating.grade != minimum else 'at'} the minimum)")
    if concerns:
        return ComplianceStatus.MANUAL_REVIEW, "; ".join(concerns)
    dated = f", rated {rated_on.isoformat()}" if rated_on else ", rating date not found"
    return ComplianceStatus.COMPLIANT, f"{rating.grade} is at or above {minimum} with a {rating.outlook} outlook{dated}"
