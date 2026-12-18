"""Credit rating rationale (licensed: read by local code only, never sent to a model, never redistributed).

Reads the rating summary at the top of a rationale, before the analysis, because the body quotes other
companies' ratings (suppliers, peers) that must never be taken for the issuer's. Every rating is keyed by its
agency, so two agencies' ratings sit side by side instead of conflicting; the policy engine takes the lower.

Fields: rating.date, rating.company, rating.agency, rating.long_term_bank_facilities, rating.short_term_bank_facilities,
rating.issuer, rating.outlook_section, rating.facilities_amount, and from the agency's key financial indicators, year
by year: rating.kfi.operating_income, .ebitda, .pat, .pat_margin, .gearing, .interest_coverage. Those are the
agency's own figures, often on adjusted bases; they are compared with the RHP, never used in its place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from ipo_note.extract.base import FieldFactory, TextIndex, parse_date
from ipo_note.extract.nse import ExtractionResult
from ipo_note.extract.rhp_sections import MONTH
from ipo_note.parse.numbers import parse_number
from ipo_note.policy.ratings import parse_rating, rating_span
from ipo_note.records import BuildClass, ExtractionMethod

# Where the summary ends and the analysis begins, in each agency's layout.
_BODY = re.compile(r"^\s*(?:Detailed\s+Rationale|Key\s+Rating\s+Drivers|Analytical\s+Approach|Rationale\s*$|"
                   r"Rationale\s+and\s+key\s+rating\s+drivers)", re.IGNORECASE | re.MULTILINE)
_DATE = re.compile(rf"({MONTH}\s+\d{{1,2}},\s*\d{{4}}|\d{{1,2}}\s+{MONTH},?\s+\d{{4}}|\d{{1,2}}[-./]\d{{1,2}}[-./]\d{{4}})",
                   re.IGNORECASE)
_COMPANY = re.compile(r"^\s*([A-Z][A-Za-z0-9&.,'()\- ]{2,90}?\s+(?:Private\s+)?(?:Limited|Ltd\.?))\s*$", re.MULTILINE)
_AMOUNT = re.compile(r"Total\s+Bank\s+Loan\s+Facilities\s+Rated\s+(?:Rs\.?|₹|INR)\s*([\d,]+(?:\.\d+)?)\s*(Crore|Cr|"
                     r"Lakh|Million)", re.IGNORECASE)
_OUTLOOK = re.compile(r"^\s*Outlook\s*[:\-–]?\s*(Stable|Positive|Negative|Developing)\b", re.IGNORECASE | re.MULTILINE)
_SCALE = {"crore": 10**7, "cr": 10**7, "lakh": 10**5, "million": 10**6}


def _lines(text: str, end: int):  # type: ignore[no-untyped-def]
    offset = 0
    for line in text[:end].split("\n"):
        yield offset, line
        offset += len(line) + 1


# ------------------------------------------------------------------------------- key financial indicators

_KFI_HEAD = re.compile(r"^(\s*(?:key\s+financial\s+indicators|key\s+financials|brief\s+financials|financial\s+performance"
                       r"|key\s+financial\s+parameters)\b)[^\n]*$", re.IGNORECASE | re.MULTILINE)
_KFI_ROWS = (
    ("rating.kfi.operating_income", "Operating income (agency)", "rupee",
     re.compile(r"^(?:total\s+)?operating\s+income|^revenue\s+from\s+operations|^total\s+income", re.IGNORECASE)),
    ("rating.kfi.ebitda", "PBILDT / EBITDA (agency)", "rupee",
     re.compile(r"^(?:pbildt|opbdita?|ebitda)\b(?!\s*(?:margin|/|%))", re.IGNORECASE)),
    ("rating.kfi.pat", "Profit after tax (agency)", "rupee",
     re.compile(r"^(?:reported\s+)?(?:profit\s+after\s+tax|pat)\b(?!\s*(?:margin|/|%))", re.IGNORECASE)),
    ("rating.kfi.pat_margin", "PAT margin (agency)", "percent",
     re.compile(r"^pat\s+margins?|^pat\s*/\s*(?:oi|operating\s+income)|^net\s+profit\s+margin", re.IGNORECASE)),
    ("rating.kfi.gearing", "Debt to net worth (agency)", "times",
     re.compile(r"gearing|debt\s*/\s*(?:adjusted\s+|tangible\s+)?net\s*worth|total\s+debt\s*/\s*(?:equity|tnw)",
                re.IGNORECASE)),
    ("rating.kfi.interest_coverage", "Interest coverage (agency)", "times",
     re.compile(r"^interest\s+coverage", re.IGNORECASE)),
)
_KFI_NUMBER = r"\(?-?\d[\d,]*(?:\.\d+)?\)?(?:%|[xX]\b)?"  # "14.03", "(5.20)", "14.03%", "8.40x"
# A cell is a figure, or a marker that holds a column without giving a value (not meaningful, not available, nil).
_KFI_CELL = rf"(?:{_KFI_NUMBER}|[Nn]\.?[MmAa]\.?|-{{1,2}}|–|—)"
_KFI_TAIL = re.compile(rf"((?:\s+{_KFI_CELL})+)\s*$")
_KFI_FIGURE = re.compile(rf"^{_KFI_NUMBER}$")
_MONTH_WORD = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
# Column headings, in the forms agencies print them. A column that is not a full year to 31 March (a quarter, a half
# year, a June balance) is kept as a column with no fiscal year, so the columns after it still line up.
_KFI_PERIOD = re.compile(
    r"\b(?P<day>\d{1,2})[-./](?P<month>\d{1,2})[-./](?P<year>20\d{2})\b"  # 31-03-2026
    r"|\b(?P<stub>(?:Q[1-4]|H[12]|[369]M)\s?(?:FY\s?)?'?(?:20\d{2}|\d{2}))\b"  # Q1FY27, H1 FY2027, 9M FY26
    r"|\bFY\s?'?(?P<fy>20\d{2}|\d{2})(?:\s?[-–/]\s?(?P<fy_end>20\d{2}|\d{2}))?\b"  # FY26, FY 2026, FY2025-26
    rf"|\b(?:\d{{1,2}}[-\s])?(?P<mon>{_MONTH_WORD})(?:[-'’](?P<yy>\d{{2}})\b|[-\s]+(?:\d{{1,2}},?\s+)?(?P<yyyy>20\d{{2}})\b)"
    r"|(?<![\d.,])(?P<span>20\d{2})\s?[-–/]\s?(?P<span_end>\d{2})(?![\d.,])"  # 2025-26
    r"|(?<![\d.,])(?P<bare>20\d{2})(?![\d.,])",  # 2026
    re.IGNORECASE)
_KFI_UNIT = re.compile(r"(?:rs\.?|₹|inr)\s*(crore|cr|lakhs?|million|mn)\b", re.IGNORECASE)
_KFI_SCALE = {"crore": 10**7, "cr": 10**7, "lakh": 10**5, "lakhs": 10**5, "million": 10**6, "mn": 10**6}


def _fy(year: str) -> str:
    number = int(year)
    return f"FY{number + 2000 if number < 100 else number}"


def _kfi_periods(line: str) -> list[str | None]:
    """Fiscal-year labels of the header columns, in order; a column that is not a year to 31 March is None."""
    periods: list[str | None] = []
    for m in _KFI_PERIOD.finditer(line):
        if m.group("year"):
            periods.append(f"FY{m.group('year')}" if (int(m.group("day")), int(m.group("month"))) == (31, 3) else None)
        elif m.group("stub"):
            periods.append(None)
        elif m.group("fy"):
            periods.append(_fy(m.group("fy_end") or m.group("fy")))
        elif m.group("mon"):
            periods.append(_fy(m.group("yy") or m.group("yyyy")) if m.group("mon").lower().startswith("mar") else None)
        elif m.group("span"):
            periods.append(_fy(m.group("span_end")))
        else:
            periods.append(_fy(m.group("bare")))
    return periods


def _header(line: str) -> list[str | None]:
    """The periods of a header line: years or dates, and no figures with decimals (those are data)."""
    return [] if re.search(r"\d\.\d", line) else _kfi_periods(line)


def _kfi_table(text: str, head: re.Match[str], limit: int) -> tuple[list[str | None], list[tuple[str, list[str], int, int]], int]:
    """(header periods, data rows as (label, cells, start, end), end of the table) under one heading, read up to the
    next heading. The header may share the heading's line ("Brief Financials (₹ crore) 31-03-2025 31-03-2026")."""
    periods = _header(head.group(0)[len(head.group(1)):])
    rows: list[tuple[str, list[str], int, int]] = []
    position, misses, table_end = head.end() + 1, 0, head.end()
    for _ in range(30):
        if position >= limit:
            break
        end = text.find("\n", position, limit)
        end = limit if end == -1 else end
        line, start = text[position:end], position
        position = end + 1
        if not periods:
            periods = _header(line)
            continue
        tail = _KFI_TAIL.search(line)
        label = line[: tail.start()].strip() if tail else ""
        if tail is None or not label:
            misses += 1
            if rows and misses >= 2:
                break
            continue
        misses = 0
        rows.append((label, tail.group(1).split(), start, end))
        table_end = end
    return periods, rows, table_end


@dataclass(frozen=True)
class _KfiValue:
    field_id: str
    name: str
    amount: Decimal
    unit: str
    period: str
    label: str
    start: int
    end: int
    printed: str


def _read_kfi(text: str, head: re.Match[str], limit: int) -> tuple[list[_KfiValue], list[str]]:
    """The values of the table under one heading, and the problems met reading it."""
    periods, rows, table_end = _kfi_table(text, head, limit)
    values: list[_KfiValue] = []
    problems: list[str] = []
    if not periods or not rows:
        return values, problems
    nearby = (_KFI_UNIT.search(head.group(0)) or _KFI_UNIT.search(text, head.end(), table_end)
              or _KFI_UNIT.search(text, table_end, min(limit, table_end + 300)))
    for label, cells, start, end in rows:
        for field_id, name, unit, pattern in _KFI_ROWS:
            if not pattern.search(label):
                continue
            if len(cells) != len(periods):
                problems.append(f"{field_id}: the agency's row '{label}' has {len(cells)} figures for {len(periods)} "
                                "columns; not read")
                break
            scale = 1
            if unit == "rupee":
                unit_match = _KFI_UNIT.search(label) or nearby
                if unit_match is None:
                    problems.append(f"{field_id}: no amount unit in the key financial indicators")
                    break
                scale = _KFI_SCALE[unit_match.group(1).lower()]
            for period, raw in zip(periods, cells, strict=True):
                if period is None or not _KFI_FIGURE.match(raw):
                    continue  # a quarter or half-year column, or a cell marked not meaningful
                parsed = parse_number(raw.rstrip("%xX").replace("(", "-").replace(")", ""))
                if parsed.ok and parsed.value is not None:
                    values.append(_KfiValue(field_id, name, parsed.value * scale, unit, period, label, start, end, raw))
            break
    return values, problems


def _key_financials(f: FieldFactory, index: TextIndex) -> None:
    """The agency's key financial indicators, year by year, from the first heading whose table yields values (a
    "Financial performance" heading over prose is passed over). A row is read only when it has one cell per header
    column, so a figure is never shifted into the wrong year; an amount needs its unit (in the row, the heading, or
    the lines around the table)."""
    text = index.text
    heads = list(_KFI_HEAD.finditer(text))
    unread: list[str] = []
    for i, head in enumerate(heads):
        limit = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        values, problems = _read_kfi(text, head, limit)
        if not values:
            unread += problems
            continue
        for v in values:
            f.add(v.field_id, v.name, v.amount, None, unit=v.unit, currency="INR" if v.unit == "rupee" else None,
                  citation=index.cite(v.start, v.end), period=v.period, row_label=v.label,
                  method=ExtractionMethod.TABLE, confidence=0.95, key_by_row=False,
                  note=f"the agency's figure, printed {v.printed}" + (" (its own adjusted basis)" if "adjust" in
                                                                       v.label.lower() else ""))
        f.problems.extend(problems)  # rows of this table that could not be read
        return
    f.problems.extend(unread)


def extract_rating_rationale(index: TextIndex, *, build_class: BuildClass = BuildClass.LICENSED) -> ExtractionResult:
    f = FieldFactory(index, build_class)
    text = index.text
    body = _BODY.search(text)
    head_end = body.start() if body is not None else min(len(text), 3000)

    dated = _DATE.search(text, 0, min(head_end, 600))
    day = parse_date(dated.group(1)) if dated else None
    company = _COMPANY.search(text, 0, head_end)

    found: dict[str, set[str]] = {"long": set(), "short": set(), "issuer": set()}
    title_spans: list[tuple[int, int, str]] = []
    for offset, line in _lines(text, head_end):
        span = rating_span(line)
        if span is None:
            continue
        rating_text = line[span[0]:span[1]].strip(" '‘’\"|:;")
        parsed = parse_rating(rating_text)
        if parsed is None or parsed.agency is None:
            continue
        lower = line.lower()
        start, end = offset + span[0], offset + span[1]
        agency = parsed.agency
        if re.search(r"issuer\s+rating", lower):
            kind = "issuer"
        elif re.search(r"long[\s-]*term", lower):
            kind = "long"
        elif re.search(r"short[\s-]*term", lower):
            kind = "short"
        else:
            title_spans.append((start, end, rating_text))
            continue
        if agency in found[kind]:
            continue
        if kind == "short" and parsed.short_term is None:
            continue
        if kind in ("long", "issuer") and parsed.grade is None and not parsed.withdrawn:
            continue
        found[kind].add(agency)
        field_id = {"long": "rating.long_term_bank_facilities", "short": "rating.short_term_bank_facilities",
                    "issuer": "rating.issuer"}[kind]
        name = {"long": "Long-term bank facilities rating", "short": "Short-term bank facilities rating",
                "issuer": "Issuer rating"}[kind]
        f.add(field_id, name, rating_text, None, citation=index.cite(start, end), row_label=agency,
              note=f"{agency}; {parsed.action or 'action not stated'}")
        f.add("rating.agency", "Rating agency", agency, None, citation=index.cite(start, end), row_label=agency)

    if not found["long"] and not found["issuer"]:
        # Some layouts state the ratings only in a title line: "'Crisil A-/Stable/Crisil A2+' assigned to Bank Debt".
        for start, end, rating_text in title_spans:
            parsed = parse_rating(rating_text)
            if parsed is not None and parsed.grade is not None and re.search(r"bank\s+(?:debt|facilit|loan)",
                                                                              text[start:end + 80], re.IGNORECASE):
                f.add("rating.long_term_bank_facilities", "Long-term bank facilities rating", rating_text, None,
                      citation=index.cite(start, end), row_label=parsed.agency, confidence=0.85,
                      note="read from the title line; the rating table was not found")
                f.add("rating.agency", "Rating agency", parsed.agency, None, citation=index.cite(start, end),
                      row_label=parsed.agency)
                found["long"].add(parsed.agency or "")
                break
    if not found["long"]:
        f.missing("rating.long_term_bank_facilities", "Long-term bank facilities rating",
                  "no long-term rating in the rating summary")
    # The date and the rated company belong to each agency's rating, so two rationales never mix.
    agencies: list[str | None] = [*sorted(found["long"] | found["issuer"] | found["short"])] or [None]
    for rated_by in agencies:
        if day is not None:
            f.add("rating.date", "Rating rationale date", day, dated, group=1, row_label=rated_by)
        else:
            f.add("rating.date", "Rating rationale date", None, None, row_label=rated_by,
                  note="no date at the top of the rationale")
        if company is not None:
            f.add("rating.company", "Rated company", " ".join(company.group(1).split()), company, group=1,
                  row_label=rated_by)
        else:
            f.add("rating.company", "Rated company", None, None, row_label=rated_by,
                  note="company name not found in the rating summary")

    outlook = _OUTLOOK.search(text)
    if outlook is not None:
        outlook_agency = next(iter(found["long"] or found["issuer"]), None)
        f.add("rating.outlook_section", "Outlook stated in the rationale", outlook.group(1).lower(), outlook, group=1,
              row_label=outlook_agency)
        for key, record in list(f.records.items()):
            if record.field_id == "rating.long_term_bank_facilities" and isinstance(record.value, str):
                parsed = parse_rating(record.value)
                if parsed and parsed.outlook and parsed.outlook != outlook.group(1).lower():
                    f.problems.append(f"{key}: the rating says {parsed.outlook} but the Outlook section says "
                                      f"{outlook.group(1).lower()}")

    amount = _AMOUNT.search(text, 0, head_end)
    if amount is not None:
        parsed_amount = parse_number(amount.group(1))
        if parsed_amount.ok and parsed_amount.value is not None:
            f.add("rating.facilities_amount", "Bank facilities rated", parsed_amount.value *
                  _SCALE[amount.group(2).lower()], amount, group=1, unit="rupee", currency="INR")
    _key_financials(f, index)
    return ExtractionResult(doc_id=index.doc_id, records=f.records, problems=f.problems)
