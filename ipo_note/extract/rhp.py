"""Red herring prospectus: offer terms, summary financials, KPIs and the basis for the offer price, plus the
facade that runs every RHP extractor.

Extractors read the standard tables of "The Offer", "Summary Financial Information" and "Basis for Offer
Price". Every value carries a citation that is checked against its page, and amounts are kept in rupees with
the printed figure and unit in the note. A value the code cannot read stays missing for the field agent or the
reviewer; a cell the document itself prints as NA is recorded as not applicable, never as zero.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from ipo_note.extract.base import FieldFactory, TextIndex, parse_date
from ipo_note.extract.periods import NUM_TOKEN, Period, Row, find_row, header_end, parse_period_header, parse_rows
from ipo_note.extract.rhp_company import extract_company_facts
from ipo_note.extract.rhp_narrative import extract_narrative
from ipo_note.extract.rhp_sections import (
    FLAGS,
    LONG_DATE,
    NUM,
    REQUIRED_SECTIONS,
    SECTION_TITLES,
    SectionMap,
    SectionSpan,
    bounds,
    is_null_token,
    locate_sections,
    normalise_title,
    period_label,
    search,
    value,
)
from ipo_note.parse.numbers import Unit, detect_unit
from ipo_note.parse.pdf_text import bold_lines
from ipo_note.records import BuildClass, ExtractionMethod, FieldStatus

__all__ = [
    "REQUIRED_SECTIONS",
    "SECTION_TITLES",
    "RhpExtraction",
    "SectionMap",
    "SectionSpan",
    "extract_basis_for_offer_price",
    "extract_financial_summary",
    "extract_kpis",
    "extract_offer_terms",
    "extract_peers",
    "extract_rhp",
    "locate_sections",
    "normalise_title",
]

_TRAILING = re.compile(rf"((?:\s+{NUM_TOKEN})+)\s*$")


# ------------------------------------------------------------------------------------------ the offer


def extract_offer_terms(f: FieldFactory, index: TextIndex, sections: SectionMap) -> None:
    start, end = bounds(index, sections, "the_offer")
    shares = r"\s+Equity\s+Shares"
    ofs = search(index, r"Offer\s+for\s+Sale\s*(?:\(\d+\)\s*)*Up\s+to\s+" + NUM + shares, start, end)
    fresh_head = r"Fresh\s+(?:Issue|Offer)\s*(?:\(\d+\)\s*)*(?:of\s+)?Up\s+to\s+"
    fresh = search(index, fresh_head + NUM + shares, start, end)
    fresh_amount = search(index, fresh_head + r"\[\s*[●•]?\s*\]" + shares + r".{0,200}?aggregating\s+(?:up\s+)?to\s+(?:₹|Rs\.?)\s*"
                          + NUM + r"\s*(million|crore|lakhs?)", start, end)
    fresh_named = search(index, r"\bFresh\s+(?:Issue|Offer)\b", start, end)
    f.number("rhp.ofs_shares", "Offer for sale (shares), per the offer document", ofs, 1, unit="shares", not_found="no offer for sale stated")
    if fresh is not None:
        f.number("rhp.fresh_issue_shares", "Fresh issue (shares), per the offer document", fresh, 1, unit="shares")
    elif fresh_amount is not None:
        unit = Unit.LAKH if fresh_amount.group(2).lower().startswith("lakh") else Unit(fresh_amount.group(2).lower())
        printed_amount = value(fresh_amount.group(1))
        f.add("rhp.fresh_issue_amount", "Fresh issue (amount), per the offer document",
              printed_amount * unit.multiplier if printed_amount is not None else None, fresh_amount, group=1, unit="rupee",
              currency="INR",
              note=f"printed {fresh_amount.group(1)} {unit.value}")
        f.add("rhp.fresh_issue_shares", "Fresh issue (shares), per the offer document", None, fresh_amount, placeholder=True, unit="shares",
              note="the fresh issue is stated by amount; its share count depends on the final offer price")
    elif fresh_named is None and ofs is not None:
        f.add("rhp.fresh_issue_shares", "Fresh issue (shares), per the offer document", Decimal(0), ofs, unit="shares",
              confidence=0.9, note="The offer table lists only an offer for sale")
    else:
        f.missing("rhp.fresh_issue_shares", "Fresh issue (shares), per the offer document",
                  "a fresh issue is mentioned but its size could not be read" if fresh_named else "offer table not read")
        if fresh_named is not None:
            f.problems.append("rhp.fresh_issue_shares: a fresh issue is mentioned but its size could not be read")
    employee = search(index, r"Employee\s+Reservation\s+Portion\s*(?:\(\d+\)\s*)*Up\s+to\s+" + NUM + shares, start, end)
    f.number("rhp.employee_reservation_shares", "Employee reservation (shares), per the offer document", employee, 1,
             unit="shares", not_found="no employee reservation stated")
    both = search(index, r"Equity\s+Shares\s+outstanding\s+prior\s+to\s+and\s+after\s+the\s+(?:Offer|Issue).{0,160}?" + NUM + shares, start, end)
    if both is not None:
        f.number("rhp.pre_issue_shares", "Shares outstanding before the offer", both, 1, unit="shares")
        f.number("rhp.post_issue_shares", "Shares outstanding after the offer", both, 1, unit="shares")
    else:
        pre = search(index, r"Equity\s+Shares\s+outstanding\s+prior\s+to\s+the\s+(?:Offer|Issue).{0,160}?" + NUM + shares, start, end)
        post = search(index, r"Equity\s+Shares\s+outstanding\s+after\s+the\s+(?:Offer|Issue).{0,160}?" + NUM + shares, start, end)
        f.number("rhp.pre_issue_shares", "Shares outstanding before the offer", pre, 1, unit="shares")
        f.number("rhp.post_issue_shares", "Shares outstanding after the offer", post, 1, unit="shares",
                 not_found="post-offer share count not stated (depends on the final price for a fresh issue)")
    # A mixed issue says "the Company will not receive any proceeds from the Offer for Sale": that sentence is about the
    # sale portion only, so a fresh issue decides the answer first.
    fresh_value = value(fresh.group(1)) if fresh is not None else None
    no_proceeds_pattern = r"(?:Our|The)\s+Company\s+will\s+not\s+receive\s+any\s+(?:portion\s+of\s+the\s+)?proceeds"
    no_proceeds = search(index, no_proceeds_pattern, start, end) or index.search(no_proceeds_pattern, flags=FLAGS)
    if (fresh_value is not None and fresh_value > 0) or fresh_amount is not None:
        f.add("rhp.offer_proceeds_to_company", "Company receives offer proceeds", True, fresh if fresh is not None else fresh_amount,
              confidence=0.95, note="the company receives the net proceeds of the fresh issue; offer-for-sale proceeds go to the selling shareholders")
    elif fresh_named is not None:
        f.missing("rhp.offer_proceeds_to_company", "Company receives offer proceeds",
                  "a fresh issue is mentioned but its size could not be read; reviewer to confirm")
    elif no_proceeds is not None:
        f.add("rhp.offer_proceeds_to_company", "Company receives offer proceeds", False, no_proceeds,
              note="Offer for sale only: proceeds go to the selling shareholders")
    elif ofs is not None and fresh_named is None:
        f.add("rhp.offer_proceeds_to_company", "Company receives offer proceeds", False, ofs, confidence=0.85,
              note="the offer table lists only an offer for sale")
    else:
        f.missing("rhp.offer_proceeds_to_company", "Company receives offer proceeds", "no statement found")


# --------------------------------------------------------------------------- multi-period table helpers


def _trailing_count(text: str, start: int, end: int) -> int:
    """Number of numeric cells at the end of the first line in [start, end)."""
    line_end = text.find("\n", start, end)
    match = _TRAILING.search(text[start : end if line_end == -1 else line_end])
    return len(re.findall(NUM_TOKEN, match.group(1))) if match else 0


def _table_periods(text: str, head_start: int, body_start: int, body_end: int) -> list[Period]:
    """Periods of the header block; when an intro sentence repeats them, the header row (the last ones) wins."""
    periods = parse_period_header(text[head_start:body_start])
    columns = _trailing_count(text, body_start, body_end)
    if columns and len(periods) > columns:
        periods = periods[-columns:]
    return periods


# ------------------------------------------------------------------------------ summary financial info


# field id -> (statement, row labels). A row is read from the first table that has it, in document order. Rows that
# appear in more than one statement with different values are tied to theirs: finance costs are an expense in the
# profit and loss statement and, as paid, a line of the cash flow statement.
#   bs  assets and liabilities    pl  profit and loss    cf  cash flows    cl  contingent liabilities    None  any
_ROWS: dict[str, tuple[str | None, tuple[str, ...]]] = {
    "rhp.revenue": (None, ("Revenue from Operations", "Revenue from operations (net)")),
    "rhp.total_income": (None, ("Total Income", "Total Revenue")),
    "rhp.pat": (None, ("Restated Profit for the year", "Restated profit for the period", "Restated profit/(loss) for the",
                       "Restated Profit / (Loss) for the", "Profit for the year", "Profit for the period",
                       "Profit after tax", "Net Profit after tax")),
    "rhp.net_worth": (None, ("Total Equity", "Net Worth", "Total equity attributable")),
    "rhp.equity_share_capital": (None, ("Equity Share Capital", "Share Capital")),
    "rhp.total_assets": ("bs", ("Total Assets",)),
    "rhp.total_liabilities": ("bs", ("Total Liabilities",)),
    "rhp.borrowings_long_term": ("bs", ("Long Term Borrowings", "Long-term Borrowings", "Non-current Borrowings",
                                        "Non Current Borrowings", "Borrowings (non-current)", "Borrowings - non-current")),
    "rhp.borrowings_short_term": ("bs", ("Short Term Borrowings", "Short-term Borrowings", "Current Borrowings",
                                         "Borrowings (current)", "Borrowings - current")),
    "rhp.lease_liabilities_long_term": ("bs", ("Long Term Lease Liabilities", "Non-current Lease Liabilities",
                                               "Lease Liabilities (non-current)")),
    "rhp.lease_liabilities_short_term": ("bs", ("Short Term Lease Liabilities", "Current Lease Liabilities",
                                                "Lease Liabilities (current)")),
    "rhp.cash_and_bank": ("bs", ("Cash and Bank Balances", "Cash and Cash Equivalents", "Cash and cash equivalent")),
    "rhp.other_bank_balances": ("bs", ("Other Bank Balances", "Bank balances other than cash and cash equivalents",
                                       "Bank Balances other than")),
    "rhp.inventories": ("bs", ("Inventories",)),
    "rhp.trade_receivables": ("bs", ("Trade Receivables",)),
    "rhp.other_income": ("pl", ("Other Income",)),
    "rhp.finance_costs": ("pl", ("Finance Costs", "Finance Cost")),
    "rhp.depreciation": ("pl", ("Depreciation and Amortisation Expenses", "Depreciation and Amortisation Expense",
                                "Depreciation and Amortization Expenses", "Depreciation and Amortization Expense",
                                "Depreciation and amortisation", "Depreciation and amortization", "Depreciation")),
    "rhp.pbt": ("pl", ("Restated Profit before tax", "Restated Profit / (Loss) before tax", "Restated profit/(loss) before tax",
                       "Profit before tax", "Profit / (Loss) before tax", "Profit/(Loss) before tax")),
    "rhp.cfo": ("cf", ("Net Cash from Operating Activities", "Net cash generated from operating activities",
                       "Net cash generated from / (used in) operating activities", "Net cash (used in) / generated from operating activities",
                       "Net cash flow from operating activities", "Net cash flows from operating activities",
                       "Net cash from / (used in) operating activities", "Net cash (used in)/ from operating activities")),
    "rhp.cfi": ("cf", ("Net Cash from / (used in) Investing Activities", "Net cash used in investing activities",
                       "Net cash (used in) / generated from investing activities", "Net cash flow from investing activities",
                       "Net cash flows from investing activities", "Net cash from investing activities",
                       "Net cash generated from / (used in) investing activities")),
    "rhp.cff": ("cf", ("Net Cash from / (used in) Financing Activities", "Net cash used in financing activities",
                       "Net cash (used in) / generated from financing activities", "Net cash flow from financing activities",
                       "Net cash flows from financing activities", "Net cash from financing activities",
                       "Net cash generated from / (used in) financing activities")),
    "rhp.net_change_in_cash": ("cf", ("Net Increase/(Decrease) in cash & cash equivalents",
                                      "Net Increase/(Decrease) in cash and cash equivalents",
                                      "Net (Decrease)/Increase in cash and cash equivalents",
                                      "Net increase / (decrease) in cash and cash equivalents",
                                      "Net increase in cash and cash equivalents", "Net decrease in cash and cash equivalents")),
    "rhp.cash_opening": ("cf", ("Cash and cash equivalents at the beginning",)),
    "rhp.cash_closing": ("cf", ("Cash and cash equivalents at the end",)),
    "rhp.contingent_liabilities": ("cl", ("Total", "Total contingent liabilities")),
}
_NAMES = {
    "rhp.revenue": "Revenue from operations",
    "rhp.total_income": "Total income",
    "rhp.pat": "Restated profit after tax",
    "rhp.net_worth": "Net worth (total equity)",
    "rhp.equity_share_capital": "Equity share capital",
    "rhp.total_assets": "Total assets",
    "rhp.total_liabilities": "Total liabilities",
    "rhp.borrowings_long_term": "Long-term borrowings",
    "rhp.borrowings_short_term": "Short-term borrowings",
    "rhp.lease_liabilities_long_term": "Long-term lease liabilities",
    "rhp.lease_liabilities_short_term": "Short-term lease liabilities",
    "rhp.cash_and_bank": "Cash and bank balances",
    "rhp.other_bank_balances": "Other bank balances",
    "rhp.inventories": "Inventories",
    "rhp.trade_receivables": "Trade receivables",
    "rhp.other_income": "Other income",
    "rhp.finance_costs": "Finance costs",
    "rhp.depreciation": "Depreciation and amortisation",
    "rhp.pbt": "Restated profit before tax",
    "rhp.cfo": "Net cash from operating activities",
    "rhp.cfi": "Net cash from investing activities",
    "rhp.cff": "Net cash from financing activities",
    "rhp.net_change_in_cash": "Net change in cash and cash equivalents",
    "rhp.cash_opening": "Cash and cash equivalents at the beginning of the period",
    "rhp.cash_closing": "Cash and cash equivalents at the end of the period",
    "rhp.contingent_liabilities": "Contingent liabilities not provided for (total)",
}
_CAPTION = re.compile(
    r"(?im)^[^\n.]{0,80}?(statement\s+of\s+assets\s+and\s+liabilities|statement\s+of\s+profit\s+and\s+loss|balance\s+sheet|"
    r"statement\s+of\s+cash\s+flows?|cash\s+flow\s+statement)[^\n.]{0,80}$"
    r"|^\s*((?:summary\s+of\s+(?:the\s+)?)?contingent\s+liabilities)\s*:?\s*$"  # a heading line, never prose
)


_AMOUNT_LINE = re.compile(r"(?m)^[^\n]*[A-Za-z][^\n]*\s\(?[\d,]+\.\d+\)?[ \t]*$")
_CL_SPAN = 3_000  # characters: a contingent liabilities summary is five to fifteen lines


def _statement_kind(caption: str) -> str:
    text = caption.lower()
    if "contingent" in text:
        return "cl"
    if "cash" in text:
        return "cf"
    if "profit" in text:
        return "pl"
    return "bs"


def _statement_tables(index: TextIndex, start: int, end: int):
    """Yield (caption, kind, periods, unit, body start, body end) for each summary statement (a heading line, not
    prose). The contingent liabilities summary has one column, so its first data line holds a single number."""
    matches = list(_CAPTION.finditer(index.text, start, end))
    for i, match in enumerate(matches):
        caption = match.group(1) or match.group(2)
        kind = _statement_kind(caption)
        body_end = matches[i + 1].start() if i + 1 < len(matches) else end
        if kind == "cl":  # one column: the first line that ends in an amount ("Bank guarantee 789.34")
            first = _AMOUNT_LINE.search(index.text, match.end(), body_end)
            body_start = first.start() if first else body_end
            body_end = min(body_end, body_start + _CL_SPAN)  # a short list: never run on into a later table's "Total"
        else:
            body_start = header_end(index.text, match.start(), body_end)
        unit = detect_unit(index.text[match.start() : body_start]) or detect_unit(index.text[max(start, match.start() - 240) : match.start()])
        yield caption, kind, _table_periods(index.text, match.start(), body_start, body_end), unit, body_start, body_end


def _add_period_row(f: FieldFactory, index: TextIndex, field_id: str, name: str, row: Row, periods: list[Period],
                    unit_kind: str, multiplier: Decimal, printed_unit: str | None, confidence: float = 0.97) -> None:
    for period, raw in zip(periods, row.cells):
        amount = value(raw)
        absent = amount is None and is_null_token(raw)
        note = f"printed {raw.strip()}" + (f" ({printed_unit})" if printed_unit else "")
        if period.kind == "stub":
            note += f"; {period.months}-month period, not annualised"
        f.add(field_id, name, None if amount is None else amount * multiplier, None,
              unit=unit_kind, currency="INR" if unit_kind == "rupee" else None, citation=index.cite(row.start, row.end),
              period=period.label, row_label=row.label, column_header=period.end.isoformat(), note=note,
              method=ExtractionMethod.TABLE, confidence=confidence, key_by_row=False,
              status=FieldStatus.NOT_APPLICABLE if absent else FieldStatus.PENDING)


def extract_financial_summary(f: FieldFactory, index: TextIndex, sections: SectionMap) -> None:
    if "summary_financial_information" not in sections.spans:
        f.problems.append("summary financial information section not found; financial rows left for review")
        for field_id in _ROWS:
            f.missing(field_id, _NAMES[field_id], "summary financial information section not found")
        return
    start, end = bounds(index, sections, "summary_financial_information")
    wanted = dict(_ROWS)
    unreadable: list[str] = []
    tables = list(_statement_tables(index, start, end))
    if not any(t[1] == "cl" for t in tables):  # the contingent liabilities summary often follows the section
        tables += [t for t in _statement_tables(index, end, min(len(index.text), end + 12_000)) if t[1] == "cl"][:1]
    for caption, kind, periods, unit, body_start, body_end in tables:
        if not periods or unit is None:
            unreadable.append(caption)
            continue
        rows = parse_rows(index.text[body_start:body_end], len(periods), offset=body_start)
        for field_id, (statement, synonyms) in list(wanted.items()):
            if statement is not None and statement != kind:
                continue
            row = find_row(rows, synonyms)
            if row is None and kind == "cl" and len(rows) == 1:
                row = rows[0]  # a single contingent liability, printed without a total
            if row is None:
                continue
            _add_period_row(f, index, field_id, _NAMES[field_id], row, periods, "rupee", unit.unit.multiplier, unit.unit.value)
            del wanted[field_id]
    for field_id in wanted:
        f.missing(field_id, _NAMES[field_id], "row not found in the summary financial statements")
    if wanted and unreadable:
        f.problems.append(f"summary tables without readable periods or unit: {', '.join(sorted(set(unreadable)))}")


# ------------------------------------------------------------------------------------------------ KPIs


_KPIS: dict[str, tuple[str, tuple[str, ...]]] = {
    "rhp.ebitda": ("EBITDA", ("EBITDA", "Restated EBITDA")),
    "rhp.ebitda_margin": ("EBITDA margin", ("EBITDA Margin", "Restated EBITDA Margin")),
    "rhp.pat_margin": ("PAT margin", ("PAT Margin", "Restated PAT Margin", "Net Profit Margin", "Profit after tax margin")),
    "rhp.revenue_growth": ("Revenue growth", ("Revenue Growth", "Growth in Revenue from Operations", "Revenue from Operations Growth")),
    "rhp.gross_margin": ("Gross profit margin", ("Gross Profit Margin", "Gross Margin")),
    "rhp.roce": ("Return on capital employed", ("ROCE", "Return on Capital Employed", "RoCE")),
    "rhp.roe": ("Return on equity", ("ROE", "Return on Equity", "RoE")),
    "rhp.order_book": ("Order book", ("Confirmed Order Book", "Order Book", "Orderbook")),
}
_ROW_UNIT = re.compile(
    r"(?:₹|Rs\.?|INR)\s*(?:in\s+)?(million|crore|lakhs?|billion)|(%)\s*$|\b(times|x)\s*$|\bdays\s*$", re.IGNORECASE
)


def _row_unit(label: str, table_unit: Unit | None) -> tuple[str, Decimal, str | None]:
    """(unit kind, multiplier, printed unit) for one KPI row, read from its unit column."""
    match = _ROW_UNIT.search(label)
    if match and match.group(1):
        word = match.group(1).lower()
        unit = Unit.LAKH if word.startswith("lakh") else Unit(word)
        return "rupee", unit.multiplier, unit.value
    if match and match.group(2):
        return "percent", Decimal(1), None
    if match and match.group(3):
        return "multiple", Decimal(1), None
    if match:
        return "days", Decimal(1), None
    if table_unit is not None:
        return "rupee", table_unit.multiplier, table_unit.value
    return "number", Decimal(1), None


def extract_kpis(f: FieldFactory, index: TextIndex, sections: SectionMap) -> None:
    """The issuer's KPI table (SEBI requires it in the basis for offer price), not the peer KPI comparison."""
    start, end = bounds(index, sections, "basis_for_offer_price")
    for head in re.finditer(r"Key\s+Performance\s+Indicators?|\bKPIs?\b", index.text[start:end], re.IGNORECASE):
        head_start = start + head.start()
        line_start = index.text.rfind("\n", start, head_start) + 1
        body_end = min(end, head_start + 9000)
        body_start = header_end(index.text, line_start, body_end)
        periods = _table_periods(index.text, line_start, body_start, body_end)
        if len(periods) < 2 or body_start - line_start > 1500:
            continue
        stop = re.compile(r"\n\s*(?:Notes?|Source)\s*:", re.IGNORECASE).search(index.text, body_start, body_end)
        rows = parse_rows(index.text[body_start : stop.start() if stop else body_end], len(periods), offset=body_start)
        if len(rows) < 3:
            continue
        table_unit = detect_unit(index.text[line_start:body_start])
        found = 0
        for field_id, (name, synonyms) in _KPIS.items():
            row = find_row(rows, synonyms)
            if row is None:
                continue
            unit_kind, multiplier, printed = _row_unit(row.label, table_unit.unit if table_unit else None)
            label = _ROW_UNIT.sub("", row.label).strip(" %") or row.label
            row = Row(label=label, cells=row.cells, start=row.start, end=row.end)
            _add_period_row(f, index, field_id, name, row, periods, unit_kind, multiplier, printed, confidence=0.95)
            found += 1
        if found:
            if not any(k.startswith("rhp.ebitda@") for k in f.records):
                f.missing("rhp.ebitda", "EBITDA", "no EBITDA row in the KPI table")
            return
    f.missing("rhp.ebitda", "EBITDA", "KPI table not found in the basis for offer price")


# --------------------------------------------------------------------------------- basis for offer price


_PEER_COLUMNS = (
    ("revenue", r"Revenue"),
    ("face_value", r"Face\s+Value"),
    ("price", r"(?:Closing|Market)\s+price|CMP"),
    ("pe", r"P\s*/\s*E"),
    ("eps_basic", r"EPS\s*\(?Basic|Basic\s+EPS"),
    ("eps_diluted", r"EPS\s*\(?Diluted|Diluted\s+EPS"),
    ("ronw", r"RoNW|Return\s+on\s+Net\s+Worth"),
    ("nav", r"NAV|Net\s+Asset\s+Value"),
)
_PEER_UNITS = {"revenue": "rupee", "face_value": "rupee_per_share", "price": "rupee_per_share", "pe": "multiple",
               "eps_basic": "rupee_per_share", "eps_diluted": "rupee_per_share", "ronw": "percent", "nav": "rupee_per_share"}
_UNIT_FRAGMENT = re.compile(r"^\(?\s*(?:₹|Rs\.?|%|in|per|share|shares|million|crore|lakhs?|times|x)[\s₹%.()\w]*\)?$", re.IGNORECASE)


def _peer_column_order(header: str) -> list[str]:
    positions = []
    for key, pattern in _PEER_COLUMNS:
        match = re.search(pattern, header, re.IGNORECASE)
        if match:
            positions.append((match.start(), key))
    return [key for _, key in sorted(positions)]


def _header_end(text: str, end: int, keyword_end: int) -> int:
    """End of the header block: the line of the last column keyword plus any unit fragments below it."""
    line_end = text.find("\n", keyword_end, end)
    position = end if line_end == -1 else line_end + 1
    while position < end:
        next_end = text.find("\n", position, end)
        line = text[position : end if next_end == -1 else next_end].strip()
        if not line or _UNIT_FRAGMENT.match(line):
            position = end if next_end == -1 else next_end + 1
            continue
        break
    return position


def extract_peers(f: FieldFactory, index: TextIndex, start: int, end: int) -> list[dict[str, object]]:
    first_row = search(index, r"\b(?:Consolidated|Standalone)\s+" + NUM_TOKEN, start, end, re.IGNORECASE)
    heading = re.compile(r"Comparison\s+(?:of\s+accounting\s+ratios\s+)?with\s+(?:listed\s+)?(?:industry\s+)?peers", re.IGNORECASE)
    # The heading is also quoted in earlier notes ("see Comparison of ... peers below"): use the last one before the rows.
    heads = list(heading.finditer(index.text, start, first_row.start() if first_row else end))
    if not heads or first_row is None:
        f.problems.append("peer comparison table not found")
        f.missing("rhp.peers", "Comparison with listed industry peers", "peer comparison table not found")
        return []
    head = heads[-1]
    header = index.text[head.end() : first_row.start()]
    columns = _peer_column_order(header)
    if len(columns) < 6:
        f.problems.append(f"peer table header not understood (columns {columns})")
        return []
    revenue_unit = detect_unit(header)
    multipliers = {"revenue": revenue_unit.unit.multiplier if revenue_unit else Decimal(1)}
    price_date = re.search(r"(?:Closing|Market)\s+price\s+(?:as\s+(?:on|at)\s+)?" + LONG_DATE, header, re.IGNORECASE)
    if price_date is not None:
        day = parse_date(re.sub(r"\s+", " ", price_date.group(1)))
        f.add("rhp.peers_price_date", "Date of peer closing prices", day, None, citation=index.cite(head.start(), first_row.start()),
              method=ExtractionMethod.TABLE, confidence=0.95)
    last_keyword = max(
        (m.end() for _, pattern in _PEER_COLUMNS for m in [re.search(pattern, header, re.IGNORECASE)] if m), default=0
    )
    body_start = _header_end(index.text, first_row.start(), head.end() + last_keyword)
    row_re = re.compile(
        r"((?:(?!\b(?:Consolidated|Standalone)\b).)+?)\s*\b(Consolidated|Standalone)\b\s+((?:" + NUM_TOKEN + r"\s+){"
        + str(len(columns) - 1) + "}" + NUM_TOKEN + r")",
        re.DOTALL,
    )
    sources = search(index, r"\n\s*(?:Source|Notes?)\s*:", first_row.start(), end, re.IGNORECASE)
    body_end = sources.start() if sources else min(end, first_row.start() + 4000)
    peers: list[dict[str, object]] = []
    for match in row_re.finditer(index.text, body_start, body_end):
        name = re.sub(r"\s+", " ", match.group(1)).strip()
        tokens = re.findall(NUM_TOKEN, match.group(3))
        row: dict[str, object] = {"name": name, "basis": match.group(2).lower(), "is_issuer": name.lower() in ("our company", "the company")}
        citation = index.cite(match.start(1) + (len(match.group(1)) - len(match.group(1).lstrip())), match.end())
        for column, raw in zip(columns, tokens):
            amount = value(raw)
            if amount is not None and column in multipliers:
                amount *= multipliers[column]
            absent = amount is None and is_null_token(raw)
            row[column] = amount
            note = f"printed {raw}" + (f" ({revenue_unit.unit.value})" if column == "revenue" and revenue_unit else "")
            if absent:
                note = f"the document prints {raw!r}" + (" (the issuer is not yet listed)" if row["is_issuer"] and column in ("price", "pe") else "")
            f.add(f"rhp.peers.{column}", f"Peer {column.replace('_', ' ')}", amount, None, citation=citation, row_label=name,
                  column_header=column, method=ExtractionMethod.TABLE, confidence=0.95, unit=_PEER_UNITS[column],
                  currency="INR" if _PEER_UNITS[column].startswith("rupee") else None, note=note,
                  status=FieldStatus.NOT_APPLICABLE if absent else FieldStatus.PENDING)
        peers.append(row)
    if not peers:
        f.problems.append("peer comparison rows could not be read")
    for row in peers:  # identity: P/E = closing price / diluted EPS for listed peers
        price, eps, pe = row.get("price"), row.get("eps_diluted"), row.get("pe")
        if isinstance(price, Decimal) and isinstance(eps, Decimal) and isinstance(pe, Decimal) and eps > 0:
            implied = (price / eps).quantize(Decimal("0.01"))
            if abs(implied - pe) > Decimal("0.02"):
                f.problems.append(f"peer {row['name']}: printed P/E {pe} but price / diluted EPS = {implied}")
    if peers and not any(row["is_issuer"] for row in peers):
        f.problems.append("peer table has no row for the issuer ('Our Company')")
    return peers


def extract_basis_for_offer_price(f: FieldFactory, index: TextIndex, sections: SectionMap) -> list[dict[str, object]]:
    start, end = bounds(index, sections, "basis_for_offer_price")
    if "basis_for_offer_price" not in sections.spans:
        f.problems.append("basis for offer price section not found")
    fv = search(index, r"face\s+value\s+of\s+(?:the\s+|each\s+)?Equity\s+Shares?\s+is\s+(?:₹|Rs\.?)\s*" + NUM, start, end)
    f.number("rhp.face_value", "Face value per share, per the offer document", fv, 1, unit="rupee_per_share", currency="INR")

    eps_head = search(index, r"Basic\s+EPS.{0,40}?Diluted\s+EPS", start, end)
    eps_row = re.compile(r"(?m)^\s*" + LONG_DATE + r"\s+(\(?-?[\d,]+\.\d+\)?)\s*\*?\s*(\(?-?[\d,]+\.\d+\)?)\s*\*?\s*(\d+|-)?")
    found_eps = 0
    if eps_head is not None:
        window_end = min(end, eps_head.end() + 1500)
        for match in eps_row.finditer(index.text, eps_head.end(), window_end):
            day = parse_date(match.group(1))
            if day is None:
                continue
            stub = (day.month, day.day) != (3, 31)
            note = "not annualised (stub period)" if stub else None
            f.add("rhp.eps_basic", "Basic EPS", value(match.group(2)), match, group=2, unit="rupee_per_share", currency="INR",
                  period=period_label(day), note=note, method=ExtractionMethod.TABLE)
            f.add("rhp.eps_diluted", "Diluted EPS", value(match.group(3)), match, group=3, unit="rupee_per_share", currency="INR",
                  period=period_label(day), note=note, method=ExtractionMethod.TABLE)
            found_eps += 1
    if found_eps == 0:
        f.missing("rhp.eps_diluted", "Diluted EPS", "EPS table not found in the basis for offer price")

    ronw_head = search(index, r"Return\s+on\s+Net\s+Worth|RoNW\s*\(%\)", start, end)
    if ronw_head is not None:
        ronw_row = re.compile(r"(?m)^\s*" + LONG_DATE + r"\s+(\(?-?[\d,]+\.\d+\)?)\s*\*?\s*(\d+|-)?")
        for match in ronw_row.finditer(index.text, ronw_head.end(), min(end, ronw_head.end() + 900)):
            day = parse_date(match.group(1))
            if day is not None:
                f.add("rhp.ronw", "Return on net worth", value(match.group(2)), match, group=2, unit="percent",
                      period=period_label(day), method=ExtractionMethod.TABLE,
                      note=None if (day.month, day.day) == (3, 31) else "not annualised (stub period)")

    nav_head = search(index, r"Net\s+Asset\s+Value\s*\(\s*[\"“]?NAV", start, end)
    if nav_head is not None:
        nav_row = re.compile(r"As\s+(?:on|at)\s+" + LONG_DATE + r"\s+" + NUM, re.IGNORECASE)
        for match in nav_row.finditer(index.text, nav_head.end(), min(end, nav_head.end() + 900)):
            day = parse_date(match.group(1))
            if day is not None:
                label = period_label(day) if (day.month, day.day) == (3, 31) else f"as at {day.isoformat()}"
                f.add("rhp.nav_per_share", "Net asset value per share", value(match.group(2)), match, group=2,
                      unit="rupee_per_share", currency="INR", period=label, method=ExtractionMethod.TABLE)
    else:
        f.missing("rhp.nav_per_share", "Net asset value per share", "NAV table not found")

    industry = search(index, r"Industry\s+Peer\s+Group\s+P\s*/\s*E", start, end)
    if industry is not None:
        for label in ("Highest", "Lowest", "Average"):
            pe_match = search(index, rf"\b{label}\s+" + NUM, industry.end(), min(end, industry.end() + 2500), re.IGNORECASE)
            f.number(f"rhp.industry_pe_{label.lower()}", f"Industry P/E ({label.lower()})", pe_match, 1, unit="multiple",
                     not_found=f"industry P/E {label.lower()} not stated")
    return extract_peers(f, index, start, end)


# ---------------------------------------------------------------------------------------------- facade


@dataclass
class RhpExtraction:
    sections: SectionMap
    factory: FieldFactory
    peers: list[dict[str, object]]
    sellers: list[dict[str, object]]
    directors: list[dict[str, object]]
    litigation: list[dict[str, object]]

    @property
    def records(self):
        return self.factory.records

    @property
    def problems(self) -> list[str]:
        return self.sections.problems + self.factory.problems


def extract_rhp(index: TextIndex, *, build_class: BuildClass = BuildClass.PUBLIC, pdf_path: Path | None = None,
                cache_dir: Path | None = None) -> RhpExtraction:
    """Every field the RHP gives. With the PDF itself (`pdf_path`), headings are told by their bold face; without it,
    by the shape of the lines."""
    sections = locate_sections(index.source)
    f = FieldFactory(index=index, build_class=build_class)
    rhp_date = index.search(r"\bDated[:\s]+" + LONG_DATE, flags=FLAGS)
    f.add("rhp.date", "Offer document date", parse_date(rhp_date.group(1)) if rhp_date else None, rhp_date, group=1)
    extract_offer_terms(f, index, sections)
    extract_financial_summary(f, index, sections)
    extract_kpis(f, index, sections)
    peers = extract_basis_for_offer_price(f, index, sections)
    facts = extract_company_facts(f, index, sections)
    extract_narrative(f, index, sections, _bold(index, sections, pdf_path, cache_dir))
    return RhpExtraction(sections=sections, factory=f, peers=peers, sellers=facts.sellers, directors=facts.directors,
                         litigation=facts.litigation)


_NARRATIVE_SECTIONS = (("our_business", 60), ("risk_factors", 30), ("industry_overview", 90))


def _bold(index: TextIndex, sections: SectionMap, pdf_path: Path | None, cache_dir: Path | None
          ) -> dict[int, frozenset[str]] | None:
    if pdf_path is None or not pdf_path.is_file():
        return None
    pages: list[int] = []
    for key, limit in _NARRATIVE_SECTIONS:
        span = sections.pages(key)
        if span is not None:
            pages += list(range(span.start, min(span.stop, span.start + limit)))
    if not pages:
        return None
    try:
        return bold_lines(pdf_path, pages, sha256=index.source.sha256, cache_dir=cache_dir)
    except Exception:  # noqa: BLE001 - fonts that pdfium cannot read: the headings are read from the line shapes
        return None
