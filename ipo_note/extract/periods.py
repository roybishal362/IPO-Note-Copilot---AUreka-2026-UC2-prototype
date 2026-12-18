"""Multi-period tables in offer documents: period headers and label-plus-numbers rows.

Restated statements, summary financials, KPI and capitalisation tables share one shape: a caption with the
unit, a header naming the periods ("As at June 30, 2026 | As at March 31, 2026 2025 2024", or "Fiscal 2026"),
then rows of a label followed by one number per period. Labels often wrap onto a line of their own, with the
numbers on the next line. Fiscal years end on March 31 in India; any other period end is a stub period, never
annualised. Periods are read from the header block only: an introductory sentence may list the same periods
in a different order, and reading it would shift every column.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ipo_note.extract.base import parse_date

_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
# A month and day with its year(s) on the same line: "June 30, 2026" or "March 31, 2026 2025 2024".
_HEADER_DATE = re.compile(rf"({_MONTH})\s+(\d{{1,2}}),?[ \t]*((?:(?:19|20)\d{{2}}\b[ \t]*)+)", re.IGNORECASE)
# A month and day whose years are printed on a row below ("As at September 30, | As at March 31,").
_OPEN_DATE = re.compile(rf"({_MONTH})\s+(\d{{1,2}})\b,?", re.IGNORECASE)
_FISCAL = re.compile(
    r"\b(?:Fiscals?(?:\s+Years?)?|Financial\s+Years?|FY|F\.Y\.)[ \t]*['’]?[ \t]*"
    r"((?:19|20)?\d{2})(?:[ \t]*[-–/][ \t]*((?:19|20)?\d{2}))?\b",
    re.IGNORECASE,
)
# "Fiscal" or "Financial Year" with the years on a row below.
_OPEN_FISCAL = re.compile(r"\b(?:Fiscals?(?:\s+Years?)?|Financial\s+Years?)\b(?![ \t]*['’]?[ \t]*(?:19|20)?\d{2}\b)", re.IGNORECASE)
_YEAR_TOKEN = re.compile(r"(?<![\w,.])(?:19|20)\d{2}(?![\w.,])")
# One numeric cell as printed: 1,234.56 | (1,234.56) | -12.5 | 37.71% | - | NA | Nil | [●], optionally starred.
NUM_TOKEN = r"(?:\(?-?\d[\d,]*(?:\.\d+)?%?\)?%?|-|–|—|NA|N\.A\.|Nil|\[●\])\*?"
_TRAILING_NUMS = re.compile(rf"((?:\s+{NUM_TOKEN})+)\s*$")
_ONLY_NUMS = re.compile(rf"^\s*{NUM_TOKEN}(?:\s+{NUM_TOKEN})*\s*$")
_TOKEN = re.compile(NUM_TOKEN)
_DATA_NUMBER = re.compile(r"(?<![\w.,])\(?-?\d[\d,]*(?:\.\d+)?%?\)?(?![\w])")
_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_DAY_OF_MONTH = re.compile(rf"{_MONTH}\s+\d{{1,2}},?", re.IGNORECASE)
_FOOTNOTE = re.compile(r"\(\d{1,2}\)|[#^@$†‡]+|\*+")
_SERIAL = re.compile(r"^\s*(?:\d{1,2}[.)]?|\(?[a-h]\)|\(?(?:i|ii|iii|iv|v|vi|vii|viii|ix|x)\))\s+(?=\S)", re.IGNORECASE)


@dataclass(frozen=True)
class Period:
    end: date
    kind: str  # fiscal_year | stub
    months: int | None

    @property
    def label(self) -> str:
        if self.kind == "fiscal_year":
            return f"FY{self.end.year}"
        months = f"{self.months}M" if self.months else "stub"
        return f"{months} to {self.end.isoformat()}"


def fiscal_months(end: date) -> int:
    """Months from the start of the Indian fiscal year (April 1) to ``end``."""
    return (end.month - 4) % 12 + 1


def _period_for(end: date) -> Period:
    if (end.month, end.day) == (3, 31):
        return Period(end=end, kind="fiscal_year", months=12)
    return Period(end=end, kind="stub", months=fiscal_months(end))


def _full_year(text: str, reference: int | None = None) -> int:
    year = int(text)
    if year >= 100:
        return year
    century = (reference // 100) * 100 if reference else 2000
    return century + year


def parse_period_header(text: str) -> list[Period]:
    """Periods in column order from a header block.

    Understands dates with their years ('As at June 30, 2026 As at March 31, 2026 2025 2024'), headings whose years
    sit on a row below ('As at September 30, | As at March 31,' over '2026 2026 2025 2024': each heading takes one
    year and the last one takes the rest), 'Fiscal 2026', 'FY 2025-26' and 'FY26'. A fiscal year named by two
    years (2025-26) ends on March 31 of the second.
    """
    events: list[tuple[int, int, str, object]] = []

    def free(a: int, b: int) -> bool:
        return not any(s < b and a < e for s, e, *_ in events)

    for match in _HEADER_DATE.finditer(text):
        events.append((match.start(), match.end(), "dated", match))
    for pattern, kind in ((_FISCAL, "fy"), (_OPEN_DATE, "open_date"), (_OPEN_FISCAL, "open_fy"), (_YEAR_TOKEN, "year")):
        for match in pattern.finditer(text):
            if free(match.start(), match.end()):
                events.append((match.start(), match.end(), kind, match))
    events.sort(key=lambda event: event[0])

    periods: list[Period] = []
    pending: list[tuple[str, re.Match[str]]] = []  # headings waiting for the year row
    years: list[int] = []
    after_fy = False

    def make(kind: str, heading: re.Match[str] | None, year: int) -> Period | None:
        if kind == "open_fy" or heading is None:
            return Period(end=date(year, 3, 31), kind="fiscal_year", months=12)
        end = parse_date(f"{heading.group(1)} {int(heading.group(2))}, {year}")
        return _period_for(end) if end is not None else None

    def flush() -> None:
        nonlocal pending, years, after_fy
        if pending and years:
            for i, (kind, heading) in enumerate(pending):
                chunk = years[i : i + 1] if i < len(pending) - 1 else years[i:]
                periods.extend(p for p in (make(kind, heading, y) for y in chunk) if p is not None)
        elif years and after_fy:  # "Fiscal 2026 2025 2024"
            periods.extend(Period(end=date(y, 3, 31), kind="fiscal_year", months=12) for y in years)
        pending, years, after_fy = [], [], False

    for _, _, kind, hit in events:
        assert isinstance(hit, re.Match)
        if kind == "year":
            years.append(int(hit.group(0)))
            continue
        if kind in ("open_date", "open_fy"):
            if years:
                flush()
            pending.append((kind, hit))
            continue
        flush()
        if kind == "dated":
            for year in re.findall(r"(?:19|20)\d{2}", hit.group(3)):
                end = parse_date(f"{hit.group(1)} {int(hit.group(2))}, {year}")
                if end is not None:
                    periods.append(_period_for(end))
        else:  # fy
            first = _full_year(hit.group(1))
            end_year = _full_year(hit.group(2), first) if hit.group(2) else first
            if hit.group(2) and end_year != first + 1:
                continue  # "FY 2024-26" is not a fiscal year
            periods.append(Period(end=date(end_year, 3, 31), kind="fiscal_year", months=12))
            after_fy = True
    flush()
    return periods


def header_end(text: str, start: int = 0, end: int | None = None, *, min_numbers: int = 2) -> int:
    """Offset of the first data line: one with at least ``min_numbers`` numbers that are not years or dates."""
    end = len(text) if end is None else end
    position = start
    while position < end:
        line_end = text.find("\n", position, end)
        line_end = end if line_end == -1 else line_end
        line = _HEADER_DATE.sub(" ", text[position:line_end])
        line = _DAY_OF_MONTH.sub(" ", line)  # "As at June 30, As at March 31," with the years on the next line
        line = re.sub(r"\(\d{1,2}\)", " ", line)
        numbers = [t for t in _DATA_NUMBER.findall(line) if not _YEAR.match(t.strip("()%"))]
        if len(numbers) >= min_numbers:
            return position
        position = line_end + 1
    return end


@dataclass(frozen=True)
class Row:
    label: str
    cells: tuple[str, ...]
    start: int  # offsets into the text the row was read from
    end: int


def clean_label(text: str) -> str:
    """Row label without serial numbers ("5 ", "(a)"), footnote markers ("(5)", "#", "*") or extra spacing."""
    text = _SERIAL.sub("", text)
    text = _FOOTNOTE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" -–:")


def parse_rows(text: str, columns: int, *, offset: int = 0) -> list[Row]:
    """Rows whose last ``columns`` tokens are numbers. A label alone on a line joins the next numbers-only line."""
    rows: list[Row] = []
    pending_label: str | None = None
    pending_start = 0
    position = 0
    for line in text.split("\n"):
        line_start, position = position, position + len(line) + 1
        stripped = line.strip()
        if not stripped:
            continue
        if _ONLY_NUMS.match(stripped):
            tokens = _TOKEN.findall(stripped)
            if pending_label is not None and len(tokens) == columns:
                rows.append(Row(clean_label(pending_label), tuple(tokens), offset + pending_start, offset + line_start + len(line)))
            pending_label = None
            continue
        tail = _TRAILING_NUMS.search(line)
        if tail is not None:
            tokens = _TOKEN.findall(tail.group(1))
            if len(tokens) >= columns:
                tokens = tokens[-columns:]  # extra leading numbers (a note number column) are not data
                label = line[: tail.start()]
                own_label = bool(clean_label(label))
                joined = pending_label is not None and (not own_label or _continues(pending_label, label))
                if joined and own_label:
                    label = f"{pending_label} {label.strip()}"
                elif joined and pending_label is not None:
                    label = pending_label
                start = pending_start if joined else line_start
                if clean_label(label):
                    rows.append(Row(clean_label(label), tuple(tokens), offset + start, offset + line_start + len(line)))
                pending_label = None
                continue
        # A text line without numbers: a heading, or a label that continues on the next line.
        if pending_label is not None and len(pending_label) < 160:
            pending_label = f"{pending_label} {stripped}"
        else:
            pending_label, pending_start = stripped, line_start
    return rows


_CONNECTOR = re.compile(r"(?:\b(?:the|of|for|and|to|in|from|on|at|by|with|net|before|after)|[,(/&-])\s*$", re.IGNORECASE)


def _continues(previous: str, label: str) -> bool:
    """A label line that carries on the text line above it: it starts in lower case, or the line above ends in a
    connecting word ("Restated profit for the" + "period/year 139.70 ...")."""
    first = label.strip()[:1]
    return bool(first) and (first.islower() or bool(_CONNECTOR.search(previous)))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def find_row(rows: list[Row], synonyms: tuple[str, ...]) -> Row | None:
    """Best row for the synonyms: an exact label first, then a label that continues with punctuation or a unit
    ("Restated profit for the year, net of tax"), then any label that starts with a synonym. Within a tier the
    earlier synonym wins, then the earlier row. "EBITDA" therefore never picks the "EBITDA Margin" row when an
    "EBITDA" row exists.
    """
    wanted = [_norm(s) for s in synonyms]
    labels = [_norm(r.label) for r in rows]
    for tier in range(3):
        for synonym in wanted:
            for row, label in zip(rows, labels):
                if match_tier(label, synonym) == tier:
                    return row
    return None


def match_tier(label: str, synonym: str) -> int | None:
    """0: same label; 1: the label goes on with punctuation or a unit; 2: it goes on with words; None: no match."""
    if not label.startswith(synonym):
        return None
    rest = label[len(synonym) :]
    if rest == "":
        return 0
    if rest[0].isalpha():
        return None  # "revenue" must not match "revenues from ..." mid-word
    following = rest.lstrip()[:1]
    if not following.isalpha() or re.match(r"^\s*(?:rs\.?|in\s|times\b|x\b|rupees\b)", rest):
        return 1
    return 2
