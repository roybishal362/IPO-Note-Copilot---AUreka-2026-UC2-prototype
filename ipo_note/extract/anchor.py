"""Anchor allocation letter: the allocation table, the scheme-wise sub-tables and the stated aggregates.

Rows are re-added and re-priced in code. A total that does not add up, or an amount that is not
shares x price, is reported as a problem rather than silently trusted.

Every line of the allocation table is also recorded on its own, with the page and the line it was read from:
anchor.allocation_rows.shares, .amount and .category, keyed by "<serial>. <name>". The category is the letter's own:
a line that the letter repeats in its table of mutual funds is a mutual_fund, in its table of insurers an insurance,
anything else other. The anchor analytics (calc/anchor.py) group these lines into investors.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from ipo_note.extract.base import FieldFactory, TextIndex, parse_date
from ipo_note.extract.nse import NUM, ExtractionResult, label
from ipo_note.parse.numbers import parse_number
from ipo_note.records import BuildClass, Citation, ExtractionMethod

_FLAGS = re.IGNORECASE | re.DOTALL
_ROW = re.compile(
    # The name may wrap over several lines but may never run into the next serial number.
    r"(?m)^\s*(\d{1,3})\.\s*((?:(?!\n\s*\d{1,3}\.\s)(?!\n\s*TOTAL\b).)*?)\s*([\d,]+)\s+(\d{1,3}\.\d{2})\s*%\s+"
    r"([\d,]+(?:\.\d{1,2})?)\s+([\d,]+\.\d{2})",
    re.DOTALL,
)
_TOTAL = re.compile(r"(?m)^\s*TOTAL\s+([\d,]+)\s+(\d{1,3}\.\d{2})\s*%\s+([\d,]+\.\d{2})")
_LONG_DATE = r"([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})"


@dataclass(frozen=True)
class AnchorRow:
    table: str
    serial: int
    name: str
    shares: Decimal
    pct_printed: Decimal
    price: Decimal
    amount: Decimal
    citation: Citation


@dataclass(frozen=True)
class AnchorTable:
    kind: str  # all | mutual_funds | insurance | other
    rows: tuple[AnchorRow, ...]
    total_shares: Decimal
    total_pct: Decimal
    total_amount: Decimal
    total_citation: Citation


@dataclass
class AnchorExtraction:
    result: ExtractionResult
    tables: list[AnchorTable] = field(default_factory=list)

    @property
    def allocations(self) -> tuple[AnchorRow, ...]:
        for table in self.tables:
            if table.kind == "all":
                return table.rows
        return ()


def _num(text: str) -> Decimal:
    parsed = parse_number(text)
    if not parsed.ok or parsed.value is None:
        raise ValueError(f"unreadable number {text!r}")
    return parsed.value


def _classify(preamble: str, total_pct: Decimal) -> str:
    if total_pct == Decimal("100.00"):
        return "all"
    lowered = preamble.lower()
    if "mutual fund" in lowered:
        return "mutual_funds"
    if "insurance" in lowered or "pension" in lowered:
        return "insurance"
    return "other"


def _parse_tables(index: TextIndex, problems: list[str]) -> list[AnchorTable]:
    tables: list[AnchorTable] = []
    cursor = 0
    for total in _TOTAL.finditer(index.text):
        segment_start, segment_end = cursor, total.start()
        segment = index.text[segment_start:segment_end]
        first_row = _ROW.search(index.text, segment_start, segment_end)
        preamble = segment[: first_row.start() - segment_start] if first_row else segment
        total_shares, total_pct, total_amount = (_num(g) for g in total.groups())
        kind = _classify(preamble[-600:], total_pct)
        rows: list[AnchorRow] = []
        for match in _ROW.finditer(index.text, segment_start, segment_end):
            name = re.sub(r"\s+", " ", match.group(2)).strip(" -")
            try:
                rows.append(
                    AnchorRow(
                        table=kind,
                        serial=int(match.group(1)),
                        name=name,
                        shares=_num(match.group(3)),
                        pct_printed=_num(match.group(4)),
                        price=_num(match.group(5)),
                        amount=_num(match.group(6)),
                        citation=index.cite(match.start(), match.end()),
                    )
                )
            except ValueError as exc:
                problems.append(f"anchor row {match.group(1)} in {kind} table: {exc}")
        serials = [r.serial for r in rows]
        if serials != list(range(1, len(rows) + 1)):
            problems.append(f"{kind} table: serial numbers are not 1..{len(rows)} ({serials[:5]}…)")
        tables.append(
            AnchorTable(
                kind=kind,
                rows=tuple(rows),
                total_shares=total_shares,
                total_pct=total_pct,
                total_amount=total_amount,
                total_citation=index.cite(total.start(), total.end()),
            )
        )
        cursor = total.end()
    return tables


_SUB_TABLE_CATEGORY = {"mutual_funds": "mutual_fund", "insurance": "insurance"}


def letter_categories(main: AnchorTable, tables: list[AnchorTable]) -> list[str]:
    """The letter's own category of each line of the allocation table: the sub-table that repeats the line.

    A line is matched to a sub-table line with the same name, shares and amount, each sub-table line used once. A
    line that is left over is matched on shares and amount alone when exactly one sub-table line fits, so a name
    that is printed a little differently in the two tables does not lose its category.
    """
    pools: dict[str, list[AnchorRow]] = {}
    for table in tables:
        if table is not main and table.kind in _SUB_TABLE_CATEGORY:
            pools.setdefault(table.kind, []).extend(table.rows)
    exact = {kind: Counter((r.name, r.shares, r.amount) for r in rows) for kind, rows in pools.items()}
    categories: list[str | None] = []
    for row in main.rows:
        found = None
        for kind in _SUB_TABLE_CATEGORY:
            key = (row.name, row.shares, row.amount)
            if exact.get(kind, Counter())[key] > 0:
                exact[kind][key] -= 1
                found = _SUB_TABLE_CATEGORY[kind]
                break
        categories.append(found)
    for i, row in enumerate(main.rows):
        if categories[i] is not None:
            continue
        fits = [(kind, r) for kind, rows in pools.items() for r in rows
                if (r.shares, r.amount) == (row.shares, row.amount) and exact[kind][(r.name, r.shares, r.amount)] > 0]
        if len(fits) == 1:
            kind, r = fits[0]
            exact[kind][(r.name, r.shares, r.amount)] -= 1
            categories[i] = _SUB_TABLE_CATEGORY[kind]
    return [c or "other" for c in categories]


def _line_records(f: FieldFactory, main: AnchorTable, tables: list[AnchorTable]) -> None:
    for row, category in zip(main.rows, letter_categories(main, tables), strict=True):
        label = f"{row.serial}. {row.name}"

        def add(field_id: str, name: str, value: Decimal | str, *, unit: str | None = None, currency: str | None = None,
                note: str | None = None, row_label: str = label, cited: Citation = row.citation) -> None:
            f.add(field_id, name, value, None, unit=unit, currency=currency, note=note, citation=cited,
                  row_label=row_label, method=ExtractionMethod.TABLE, confidence=0.95)

        add("anchor.allocation_rows.shares", f"Shares allocated to {row.name}", row.shares, unit="shares")
        add("anchor.allocation_rows.amount", f"Amount allocated to {row.name}", row.amount, unit="rupee", currency="INR")
        add("anchor.allocation_rows.category", f"Category of {row.name}", category,
            note={"mutual_fund": "repeated in the letter's table of mutual funds",
                  "insurance": "repeated in the letter's table of insurers"}.get(
                      category, "in neither the mutual-fund nor the insurer table of the letter"))


def _check_tables(tables: list[AnchorTable], price: Decimal | None, anchor_total: Decimal | None, problems: list[str]) -> None:
    for table in tables:
        shares = sum((r.shares for r in table.rows), Decimal(0))
        amount = sum((r.amount for r in table.rows), Decimal(0))
        if shares != table.total_shares:
            problems.append(f"{table.kind} table: rows add to {shares} shares, but TOTAL says {table.total_shares}")
        if amount != table.total_amount:
            problems.append(f"{table.kind} table: rows add to ₹{amount}, but TOTAL says ₹{table.total_amount}")
        for row in table.rows:
            if row.shares * row.price != row.amount:
                problems.append(f"{table.kind} row {row.serial}: {row.shares} x {row.price} != printed amount {row.amount}")
            if price is not None and row.price != price:
                problems.append(f"{table.kind} row {row.serial}: price {row.price} differs from the allocation price {price}")
            if anchor_total:
                pct = (row.shares * 100 / anchor_total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if pct != row.pct_printed:
                    problems.append(f"{table.kind} row {row.serial}: printed {row.pct_printed}% but shares give {pct}%")


def extract_anchor_letter(index: TextIndex, *, build_class: BuildClass = BuildClass.PUBLIC) -> AnchorExtraction:
    f = FieldFactory(index=index, build_class=build_class)

    letter_date = index.search(r"\bDate:\s*" + _LONG_DATE, flags=_FLAGS)
    f.add("anchor.letter_date", "Anchor letter date", parse_date(letter_date.group(1)) if letter_date else None, letter_date, group=1)
    meeting = index.search(r"meeting\s+held\s+on\s+" + _LONG_DATE, flags=_FLAGS)
    f.add("anchor.allocation_date", "Anchor allocation finalised on", parse_date(meeting.group(1)) if meeting else None, meeting, group=1)

    head = index.search(
        r"allocation\s+of\s+" + NUM + r"\s+Equity\s+Shares\s+in\s+aggregate,?\s+to\s+Anchor\s+Investors\s+at\s+the\s+"
        + label("Anchor Investor Allocation Price of")
        + r"\s+(?:₹|Rs\.?)\s*"
        + NUM,
        flags=_FLAGS,
    )
    f.number("anchor.total_shares", "Anchor shares allocated", head, 1, unit="shares")
    f.number("anchor.price", "Anchor allocation price", head, 2, unit="rupee_per_share", currency="INR")
    f.number(
        "anchor.share_premium",
        "Share premium per share",
        index.search(r"share\s+premium\s+of\s+(?:₹|Rs\.?)\s*" + NUM, flags=_FLAGS),
        1,
        unit="rupee_per_share",
        currency="INR",
    )

    mf = index.search(
        r"allocation\s+of\s+" + NUM + r"\s+Equity\s+Shares\s+to\s+the\s+Anchor\s+Investors,\s+" + NUM
        + r"\s+Equity\s+Shares\s+\(i\.e\.\s*" + NUM + r"%.{0,80}?allocated\s+to\s+(\d+)\s+domestic\s+Mutual\s+Funds"
        + r"(?:\s+applied\s+through\s+a\s+total\s+of\s+(\d+)\s+schemes)?",
        flags=_FLAGS,
    )
    f.number("anchor.mf_shares", "Shares allocated to domestic mutual funds", mf, 2, unit="shares", not_found="no mutual-fund statement")
    f.number("anchor.mf_pct", "Mutual-fund share of the anchor book", mf, 3, unit="percent", not_found="no mutual-fund statement")
    f.number("anchor.mf_count", "Domestic mutual funds", mf, 4, unit="count", not_found="no mutual-fund statement")
    if mf is not None and mf.group(5):
        f.number("anchor.mf_schemes", "Mutual-fund schemes", mf, 5, unit="count")

    ins = index.search(
        r"allocation\s+of\s+" + NUM + r"\s+Equity\s+Shares\s+to\s+the\s+Anchor\s+Investors,\s+" + NUM
        + r"\s+Equity\s+Shares\s+\(i\.e\.\s*" + NUM + r"%.{0,80}?allocated\s+to\s+(\d+)\s+Life\s+Insurance\s+Compan(?:y|ies)"
        + r"(?:\s+\(through\s+(\d+)\s+schemes\))?",
        flags=_FLAGS,
    )
    f.number("anchor.insurance_shares", "Shares allocated to life insurers", ins, 2, unit="shares", not_found="no life-insurer statement")
    f.number("anchor.insurance_pct", "Life-insurer share of the anchor book", ins, 3, unit="percent", not_found="no life-insurer statement")
    f.number("anchor.insurance_count", "Life insurers", ins, 4, unit="count", not_found="no life-insurer statement")
    if ins is not None and ins.group(5):
        f.number("anchor.insurance_schemes", "Life-insurer schemes", ins, 5, unit="count")

    rhp = index.search(r"Red\s+Herring\s+Prospectus\s+dated\s+" + _LONG_DATE, flags=_FLAGS)
    f.add("anchor.rhp_date_referenced", "Offer document date cited by the letter", parse_date(rhp.group(1)) if rhp else None, rhp, group=1)
    ad = index.search(r"price\s+band\s+advertisement\s+dated\s+" + _LONG_DATE + r"\s+and\s+published\s+on\s+" + _LONG_DATE, flags=_FLAGS)
    f.add("anchor.ad_date_referenced", "Price-band advertisement date cited", parse_date(ad.group(1)) if ad else None, ad, group=1)
    f.add("anchor.ad_published_referenced", "Price-band advertisement publication date cited", parse_date(ad.group(2)) if ad else None, ad, group=2)

    tables = _parse_tables(index, f.problems)
    price = f.records["anchor.price"].value if f.records.get("anchor.price") else None
    total = f.records["anchor.total_shares"].value if f.records.get("anchor.total_shares") else None
    _check_tables(tables, price if isinstance(price, Decimal) else None, total if isinstance(total, Decimal) else None, f.problems)
    main = next((t for t in tables if t.kind == "all"), None)
    if main is None:
        f.problems.append("no allocation table with a 100% total was found")
    else:
        f.add("anchor.allocation_rows", "Allocations listed", Decimal(len(main.rows)), None, unit="count",
              note="Counted from the allocation table", confidence=0.95, citation=main.total_citation)
        if isinstance(total, Decimal) and main.total_shares != total:
            f.problems.append(f"allocation table total {main.total_shares} differs from the letter's stated {total}")
        _line_records(f, main, tables)
    result = ExtractionResult(doc_id=index.doc_id, records=f.records, problems=f.problems)
    return AnchorExtraction(result=result, tables=tables)
