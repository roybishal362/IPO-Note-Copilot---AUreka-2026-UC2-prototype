"""Anchor book analytics (Data Document 4.4): who the anchors are, how concentrated the book is, how much is domestic.

The allocation letter lists lines, not investors. A fund house that invests through several schemes appears on several
lines but is one investor, and the letter counts it so ("12 mutual funds applied through 25 schemes"). The lines are
therefore grouped into investors first, and the letter's own counts are then used to test the grouping.

- Category. The letter's own tables decide the mutual funds and the life insurers. Every other line is read from its name,
  and only as far as a name proves it: an alternative investment fund, a foreign portfolio investor, or "other".
- Origin (domestic, foreign, not classified). Mutual funds and life insurers in the letter's tables are domestic. For the
  rest the name rules in anchor_origin.yaml decide, and a name that proves nothing stays *not classified*: it is shown
  beside the domestic and foreign shares, never folded into either, until the reviewer decides it.
- Concentration is measured on investors (the grouped lines), largest first: the share of the largest investor, of the
  five and of the ten largest. Every figure is a metric with its formula and its lines as inputs, so it is a live formula
  in the Working workbook and is recalculated in Excel by the parity check.
- Checks tie the analytics to the letter: the lines add up to the shares the letter says it allocated, shares times the
  price equals the amounts printed, and the mutual-fund and insurer figures the letter states (shares, share of the book,
  number of funds, number of schemes) equal what the grouping gives.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from functools import cache

from ipo_note.calc.core import HUNDRED, ZERO, MetricBook, Q, div, missing
from ipo_note.calc.inputs import AnchorLine, CalcInputs, ReviewerInputs
from ipo_note.config.models import AnchorRules
from ipo_note.records import Basis

CATEGORIES = ("mutual_fund", "insurance", "aif", "fpi", "other")
CATEGORY_LABEL = {"mutual_fund": "Mutual funds", "insurance": "Life insurers", "aif": "Alternative investment funds",
                  "fpi": "Foreign portfolio investors", "other": "Other investors"}
ORIGINS = ("domestic", "foreign", "unclassified")
ORIGIN_LABEL = {"domestic": "Domestic institutions", "foreign": "Foreign investors", "unclassified": "Not classified"}
TOP_N = (5, 10)
UNCLASSIFIED_MAJOR_PCT = Decimal(10)  # a tenth of the book or more with no known origin makes the split unreliable


# ------------------------------------------------------------------------------------------------ names


_STUCK_ACCOUNT = re.compile(r"(?<=[A-Z])\s*[-–]?\s*A/C\b")  # "TRUSTEE LTDA/C", "TRUSTEE LTD-A/C", "TRUSTEE LTD - A/C"
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")  # a name read before the text layer was normalised: a gap between words
_FUND_HOUSE = re.compile(r"^(.*?\bMUTUAL FUND)\b")
_SEPARATOR = re.compile(r"\s+[-–]\s+|\s+A/C\b|\s+ACCOUNT\b")
_HOUSE_WORDS = ("MUTUAL FUND", "TRUSTEE", "INSURANCE", "ASSURANCE", "LIFE")


def clean(name: str) -> str:
    """A name as it is compared: upper case, one space between words, no dots, commas or brackets."""
    text = _STUCK_ACCOUNT.sub(" A/C", _CONTROL.sub(" ", name).upper().replace("&", " AND "))
    text = re.sub(r"[,;:()\[\]'\"`]", " ", text).replace(".", "")
    return re.sub(r"\s+", " ", text).strip(" -–")


def stem(name: str) -> str:
    """The investor's own name, without the scheme, account or sub-fund it invests through."""
    text = clean(name)
    house = _FUND_HOUSE.match(text)
    if house:
        return house.group(1)
    cut = _SEPARATOR.search(text)
    return text[: cut.start()] if cut else text


def investor_key(letter_category: str, stem_text: str) -> str:
    """Lines of one fund house or one insurer share their first word ("HDFC MUTUAL FUND", "HDFC MUTUAL FUND TRUSTEE
    CO", "HDFC INNOVATION FUND"); any other investor is its own name."""
    if letter_category in ("mutual_fund", "insurance"):
        words = [w for w in stem_text.split() if w != "THE"]
        return f"{letter_category}:{words[0] if words else stem_text}"
    return f"{letter_category}:{stem_text}"


def _label(stems: list[str]) -> str:
    """How an investor is shown: its most common printed name, else what its lines' names have in common."""
    marked = [s for s in stems if any(word in s for word in _HOUSE_WORDS)] or stems
    top, count = Counter(marked).most_common(1)[0]
    if count * 2 > len(marked):  # a clear majority; a tie between two names is shown as what they share
        return top
    common: list[str] = []
    for words in zip(*(s.split() for s in marked), strict=False):
        if len(set(words)) != 1:
            break
        common.append(words[0])
    return " ".join(common) or marked[0]


# ------------------------------------------------------------------------------------------ classification


REVIEWER_BASIS = "decided by the reviewer"


@dataclass(frozen=True)
class Verdict:
    category: str
    origin: str
    basis: str


def _phrase(entry: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Z0-9])" + r"\s+".join(re.escape(word) for word in entry.split()) + r"(?![A-Z0-9])")


@cache
def _matchers(rules: AnchorRules) -> dict[str, tuple[tuple[str, re.Pattern[str]], ...]]:
    return {name: tuple((entry, _phrase(entry)) for entry in getattr(rules, name))
            for name in ("foreign_forms", "foreign_places", "foreign_institutions", "aif_phrases",
                         "domestic_institutions")}


def _hits(rules: AnchorRules, group: str, text: str) -> list[str]:
    return [entry for entry, pattern in _matchers(rules)[group] if pattern.search(text)]


def classify(letter_category: str, text: str, rules: AnchorRules, decided: str | None = None) -> Verdict:
    """Category, origin and the reason, from the letter's table, the reviewer's decision or the investor's name."""
    named = _by_name(text, rules)
    if letter_category == "mutual_fund":
        verdict = Verdict("mutual_fund", "domestic", "listed in the letter's table of domestic mutual funds")
    elif letter_category == "insurance":
        verdict = Verdict("insurance", "domestic", "listed in the letter's table of life insurers")
    else:
        verdict = named
    if decided in ("domestic", "foreign"):
        category = verdict.category
        if decided == "foreign" and category in ("other", "aif"):
            category = "fpi"
        elif decided == "domestic" and category == "fpi":
            category = "other"
        return Verdict(category, decided, REVIEWER_BASIS)
    return verdict


def _by_name(text: str, rules: AnchorRules) -> Verdict:
    foreign = [(group, hit) for group in ("foreign_forms", "foreign_places", "foreign_institutions")
               for hit in _hits(rules, group, text)]
    aif = _hits(rules, "aif_phrases", text)
    domestic = _hits(rules, "domestic_institutions", text)
    seen_foreign = ", ".join(f"'{hit}'" for _, hit in foreign)
    seen_domestic = ", ".join(f"'{hit}'" for hit in aif + domestic)
    if foreign and (aif or domestic):
        return Verdict("other", "unclassified", f"the name matches foreign ({seen_foreign}) and Indian ({seen_domestic}) "
                                                 "rules, so it is left to the reviewer")
    if foreign:
        return Verdict("fpi", "foreign", f"the name shows a foreign investor: {seen_foreign}")
    if aif:
        return Verdict("aif", "domestic", f"the name says it is an alternative investment fund ({seen_domestic})")
    if domestic:
        return Verdict("other", "domestic", f"the name shows an Indian institution: {seen_domestic}")
    return Verdict("other", "unclassified", "nothing in the name says whether it is domestic or foreign")


# ----------------------------------------------------------------------------------------------- investors


@dataclass(frozen=True)
class Investor:
    rank: int  # by shares, largest first (ties by name)
    key: str
    label: str
    category: str
    origin: str
    basis: str
    lines: tuple[AnchorLine, ...]
    shares: Decimal  # of the lines whose shares could be read
    complete: bool  # every line's shares could be read

    @property
    def decided_by_reviewer(self) -> bool:
        return self.basis.startswith(REVIEWER_BASIS)

    @property
    def decided_by_name(self) -> bool:
        return self.category not in ("mutual_fund", "insurance") and self.origin != "unclassified" and \
            not self.decided_by_reviewer


@dataclass(frozen=True)
class AnchorBook:
    """The investors behind the lines, largest first, for the workbook and the note (the numbers are metrics)."""

    investors: tuple[Investor, ...]
    lines: tuple[AnchorLine, ...]

    @property
    def total_shares(self) -> Decimal:
        return sum((i.shares for i in self.investors), ZERO)

    def share_of_book(self, investor: Investor) -> Decimal | None:
        total = self.total_shares
        return investor.shares / total * HUNDRED if total else None

    def with_origin(self, origin: str) -> tuple[Investor, ...]:
        return tuple(i for i in self.investors if i.origin == origin)

    def with_category(self, category: str) -> tuple[Investor, ...]:
        return tuple(i for i in self.investors if i.category == category)


def build_investors(lines: tuple[AnchorLine, ...], decided: dict[str, str], rules: AnchorRules) -> tuple[Investor, ...]:
    groups: dict[str, list[AnchorLine]] = {}
    for line in lines:
        groups.setdefault(investor_key(line.letter_category, stem(line.name)), []).append(line)
    built = []
    for key, members in groups.items():
        letter_category = key.split(":", 1)[0]
        verdict = classify(letter_category, " | ".join(clean(m.name) for m in members), rules, decided.get(key))
        built.append((key, _label([stem(m.name) for m in members]), verdict, tuple(members)))
    sized = [(sum((m.shares.value for m in members if m.shares.value is not None), ZERO), key, label, verdict, members)
             for key, label, verdict, members in built]
    sized.sort(key=lambda s: (-s[0], s[2], s[1]))
    return tuple(
        Investor(rank=rank, key=key, label=label, category=verdict.category, origin=verdict.origin, basis=verdict.basis,
                 lines=members, shares=shares, complete=all(m.shares.value is not None for m in members))
        for rank, (shares, key, label, verdict, members) in enumerate(sized, start=1))


# ------------------------------------------------------------------------------------------------ metrics


def _pct(book: MetricBook, metric_id: str, name: str, part: Q, whole: Q, what: str) -> Q:
    return book.add(metric_id, name, basis=Basis.STANDARD, unit="percent", formula=f"{what} ÷ shares in the allocation "
                    "lines × 100", inputs=[part, whole],
                    compute=lambda held, listed: div(held, listed, "shares in the allocation lines") * HUNDRED)


def _sum(book: MetricBook, metric_id: str, name: str, formula: str, parts: list[Q], *, unit: str = "shares",
         note: str | None = None) -> Q:
    return book.add(metric_id, name, basis=Basis.STANDARD, unit=unit, formula=formula, inputs=parts,
                    compute=lambda *amounts: sum(amounts), note=note)


def _count(book: MetricBook, metric_id: str, name: str, formula: str, items: list[Q], note: str | None = None) -> Q:
    return book.add(metric_id, name, basis=Basis.STANDARD, unit="count", formula=formula, inputs=items,
                    compute=lambda *counted: Decimal(len(counted)), note=note)


def compute_anchor(book: MetricBook, x: CalcInputs, r: ReviewerInputs, rules: AnchorRules) -> AnchorBook | None:
    """Metrics and checks for the anchor book; None when the letter's lines were not read (nothing to analyse)."""
    if not x.anchor_lines:
        return None
    investors = build_investors(x.anchor_lines, dict(r.anchor_origin), rules)
    result = AnchorBook(investors=investors, lines=x.anchor_lines)

    listed = _sum(book, "anchor.book.shares_listed", "Shares in the anchor allocation lines",
                  "sum of the shares of every allocation line", [line.shares for line in x.anchor_lines])
    value = book.add("anchor.book.value_listed", "Value of the anchor allocation", basis=Basis.STANDARD, unit="rupee",
                     formula="shares in the allocation lines × anchor allocation price", inputs=[listed, x.anchor_price],
                     compute=lambda total_shares, price: total_shares * price)
    printed = _sum(book, "anchor.book.value_printed", "Anchor allocation amounts as printed",
                   "sum of the amounts printed against each allocation line",
                   [line.printed_amount for line in x.anchor_lines], unit="rupee")
    for investor in investors:
        held = _sum(book, f"anchor.investor.shares@{investor.rank}", f"Shares allocated to {investor.label}",
                    "sum of the shares of the investor's allocation lines", [line.shares for line in investor.lines],
                    note=f"{len(investor.lines)} allocation line{'s' if len(investor.lines) != 1 else ''}")
        _pct(book, f"anchor.investor.share@{investor.rank}", f"Share of the anchor book: {investor.label}", held,
             listed, "investor shares")
        _sum(book, f"anchor.investor.amount@{investor.rank}", f"Amount allocated to {investor.label}",
             "sum of the amounts printed against the investor's allocation lines",
             [line.printed_amount for line in investor.lines], unit="rupee")

    _count(book, "anchor.book.investors", "Distinct anchor investors",
           "investors after the lines of one fund house or insurer are combined", _shares(book, investors))
    for n in TOP_N:
        largest = _shares(book, investors[:n])
        many = len(investors) != 1
        note = f"the book has only {len(investors)} investor{'s' if many else ''}" if len(investors) < n else None
        top = _sum(book, f"anchor.concentration.top{n}_shares", f"Shares held by the {n} largest investors",
                   f"sum of the shares of the {n} largest investors", largest, note=note)
        _pct(book, f"anchor.concentration.top{n}_share", f"Top {n} concentration", top, listed,
             f"shares of the {n} largest investors")

    for category in CATEGORIES:
        members = [i for i in investors if i.category == category]
        stated_for = {"mutual_fund": "mf", "insurance": "insurance"}.get(category)
        if not members and not (stated_for and _stated(x, f"{stated_for}_shares").ok):
            continue
        words = CATEGORY_LABEL[category].lower()
        shares = _group_total(book, f"anchor.category.shares@{category}", f"Shares allocated to {words}",
                              f"sum of the shares of the {words}", members)
        _pct(book, f"anchor.category.share@{category}", f"Share of the anchor book: {words}", shares, listed,
             f"shares of the {words}")
    for origin in ORIGINS:
        members = [i for i in investors if i.origin == origin]
        if not members:
            continue
        shares = _group_total(book, f"anchor.origin.shares@{origin}", f"Shares allocated to: {ORIGIN_LABEL[origin].lower()}",
                              f"sum of the shares of the investors that are {ORIGIN_LABEL[origin].lower()}", members)
        _pct(book, f"anchor.origin.share@{origin}", f"Share of the anchor book: {ORIGIN_LABEL[origin].lower()}", shares,
             listed, f"shares of the investors that are {ORIGIN_LABEL[origin].lower()}")

    counts: dict[str, Q] = {}
    for letter, prefix, houses, accounts in (("mutual_fund", "mf", "mf_funds", "mf_schemes"),
                                             ("insurance", "insurance", "insurers", "insurance_schemes")):
        members = [i for i in investors if i.category == letter]
        word = {"mutual_fund": "mutual fund", "insurance": "insurer"}[letter]
        counts[houses] = _count(book, f"anchor.participation.{houses}", f"Distinct {word}s",
                                f"{word}s after the lines of one house are combined", _shares(book, members))
        distinct = {clean(line.name): line for i in members for line in i.lines}
        counts[accounts] = _count(book, f"anchor.participation.{accounts}",
                                  f"Distinct {word} {'schemes' if letter == 'mutual_fund' else 'schemes or accounts'}",
                                  "distinct allocation lines in the letter's table, by name",
                                  [line.shares for line in distinct.values()])

    _checks(book, x, listed, value, printed, counts)
    return result


def _stated(x: CalcInputs, key: str) -> Q:
    return x.anchor_stated.get(key) or missing(f"anchor.{key}", f"{key} as the letter states",
                                               note="the letter does not say")


def _shares(book: MetricBook, investors: list[Investor] | tuple[Investor, ...]) -> list[Q]:
    return [book.q(f"anchor.investor.shares@{i.rank}") for i in investors]


def _group_total(book: MetricBook, metric_id: str, name: str, formula: str, members: list[Investor]) -> Q:
    if members:
        return _sum(book, metric_id, name, formula, _shares(book, members))
    return book.add(metric_id, name, basis=Basis.STANDARD, unit="shares", formula=formula + " (there are none)",
                    inputs=[], compute=lambda: ZERO)


def _checks(book: MetricBook, x: CalcInputs, listed: Q, value: Q, printed: Q, counts: dict[str, Q]) -> None:
    book.check("anchor.lines_add_to_total", "The allocation lines add up to the shares the letter says it allocated",
               x.anchor_shares, listed, severity="major",
               note="a difference means a line was missed or misread, or the letter's total is wrong")
    book.check("anchor.value_matches_printed", "Shares × the allocation price equal the amounts printed in the table",
               printed, value, tolerance=Decimal("0.01"), severity="major",
               note="a difference means a line was misread or an amount in the letter is wrong")
    for prefix, category, words in (("mf", "mutual_fund", ("mutual funds", "mutual fund houses", "mutual-fund schemes")),
                                    ("insurance", "insurance", ("life insurers", "life insurers", "insurer schemes"))):
        shares = book.metrics.get(f"anchor.category.shares@{category}")
        share = book.metrics.get(f"anchor.category.share@{category}")
        houses = counts["mf_funds" if prefix == "mf" else "insurers"]
        schemes = counts["mf_schemes" if prefix == "mf" else "insurance_schemes"]
        pairs = (
            (f"anchor.{prefix}_shares_match_letter", f"Shares to {words[0]} equal what the letter states",
             _stated(x, f"{prefix}_shares"), book.q(f"anchor.category.shares@{category}") if shares else None, ZERO),
            (f"anchor.{prefix}_share_matches_letter", f"The share of the book held by {words[0]} equals what the letter "
             "states", _stated(x, f"{prefix}_pct"), book.q(f"anchor.category.share@{category}") if share else None,
             Decimal("0.005")),
            (f"anchor.{prefix}_count_matches_letter", f"The number of {words[1]} equals what the letter states",
             _stated(x, f"{prefix}_count"), houses, ZERO),
            (f"anchor.{prefix}_schemes_match_letter", f"The number of {words[2]} equals what the letter states",
             _stated(x, f"{prefix}_schemes"), schemes, ZERO),
        )
        for check_id, description, expected, actual, tolerance in pairs:
            if expected.ok and actual is not None:  # a letter that does not state a figure cannot be checked against it
                book.check(check_id, description, expected, actual, tolerance=tolerance, severity="major",
                           note="the letter's own count and the grouping of its lines disagree: check how the lines "
                                "are grouped into investors")
