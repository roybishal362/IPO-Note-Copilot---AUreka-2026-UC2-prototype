"""Exchange documents: NSE "Issue Information" page and "Security Parameters (Post Anchor)".

Both follow NSE's standard layouts, so labels are matched with whitespace-tolerant patterns (labels often
wrap across lines in browser printouts). Every value carries a citation whose quote is checked against the
cited page. A label that is absent gives a MISSING field, never a default.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from ipo_note.extract.base import FieldFactory, TextIndex, parse_date
from ipo_note.records import IST, BuildClass, ExtractedFieldRecord, SnapshotRecord

NUM = r"([\d,]+(?:\.\d+)?)"
RS = r"(?:Rs\.?|₹|INR|Re\.?)\s*"
DATE = r"(\d{1,2}-[A-Za-z]{3}-\d{4})"
_FLAGS = re.IGNORECASE | re.DOTALL


def label(text: str) -> str:
    """'Maximum Bid Quantity' -> a pattern that tolerates line breaks between the words."""
    return r"\s+".join(re.escape(word) for word in text.split())


@dataclass
class ExtractionResult:
    doc_id: str
    records: dict[str, ExtractedFieldRecord]
    problems: list[str] = field(default_factory=list)
    snapshot: SnapshotRecord | None = None

    def value(self, field_id: str):
        record = self.records.get(field_id)
        return None if record is None else record.value


def to_24h(text: str) -> str | None:
    """'4:00 P.M.' -> '16:00'; returns None if the time cannot be read."""
    match = re.match(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*([AaPp])\.?\s*[Mm]\.?\s*$", text)
    if not match:
        return None
    hour, minute, half = int(match.group(1)), int(match.group(2) or 0), match.group(3).lower()
    if not (1 <= hour <= 12 and 0 <= minute < 60):
        return None
    hour = hour % 12 + (12 if half == "p" else 0)
    return f"{hour:02d}:{minute:02d}"


def _date_field(f: FieldFactory, field_id: str, name: str, match: re.Match[str] | None, group: int) -> None:
    if match is None:
        f.missing(field_id, name, "label not found in the document")
        return
    value = parse_date(match.group(group))
    if value is None:
        f.problems.append(f"{field_id}: unreadable date {match.group(group)!r}")
    f.add(field_id, name, value, match, group=group)


def _text_field(f: FieldFactory, field_id: str, name: str, match: re.Match[str] | None, group: int = 1) -> None:
    if match is None:
        f.missing(field_id, name, "label not found in the document")
        return
    value = re.sub(r"\s+", " ", match.group(group)).strip(' "')
    f.add(field_id, name, value or None, match, group=group)


def _issue_composition(f: FieldFactory, index: TextIndex) -> None:
    sentence = index.search(r"Initial\s+Public\s+(?:Offer|Issue)\b(.{0,700}?Equity\s+Shares\))", flags=_FLAGS)
    if sentence is None:
        sentence = index.search(r"Issue\s+size\s+(.{0,700}?Equity\s+Shares\)?)", flags=_FLAGS)
    if sentence is None:
        for fid, name in (
            ("issue.ofs_shares", "Offer for sale (shares)"),
            ("issue.fresh_issue_shares", "Fresh issue (shares)"),
            ("issue.employee_reservation_shares", "Employee reservation (shares)"),
            ("issue.anchor_portion_shares", "Anchor portion (shares)"),
        ):
            f.missing(fid, name, "issue-size statement not found")
        return
    span_start, span_end = sentence.span()

    def within(pattern: str) -> re.Match[str] | None:
        return re.compile(pattern, _FLAGS).search(index.text, span_start, span_end)

    ofs = within(label("Offer for Sale of up to") + r"\s+" + NUM + r"\s+Equity\s+Shares")
    fresh = within(label("Fresh Issue of up to") + r"\s+" + NUM + r"\s+Equity\s+Shares")
    f.number("issue.ofs_shares", "Offer for sale (shares)", ofs, 1, unit="shares", not_found="no offer for sale in the issue-size statement")
    if fresh is not None:
        f.number("issue.fresh_issue_shares", "Fresh issue (shares)", fresh, 1, unit="shares")
    elif ofs is not None:
        f.add(
            "issue.fresh_issue_shares",
            "Fresh issue (shares)",
            Decimal(0),
            sentence,
            unit="shares",
            confidence=0.9,
            note="The issue-size statement lists only an offer for sale; confirm against the offer document",
        )
    else:
        f.missing("issue.fresh_issue_shares", "Fresh issue (shares)", "not stated")
    f.number(
        "issue.employee_reservation_shares",
        "Employee reservation (shares)",
        within(label("Employee Reservation Portion of up to") + r"\s+" + NUM),
        1,
        unit="shares",
        not_found="no employee reservation stated",
    )
    f.number(
        "issue.anchor_portion_shares",
        "Anchor portion (shares)",
        # Browser printouts can split this phrase across a page break with navigation text in between.
        within(r"Anchor\b.{0,240}?(?:reservation\s+)?portion\s+of\s+" + NUM),
        1,
        unit="shares",
        not_found="no anchor portion stated",
    )


def _common_issue_terms(f: FieldFactory, index: TextIndex) -> None:
    _text_field(
        f,
        "issue.symbol",
        "Exchange symbol",
        index.search(r"(?i:security\s+)?(?i:symbol)\s+([A-Z][A-Z0-9&\-]{1,19})\b", flags=re.DOTALL),
    )
    period = index.search(label("Issue Period") + r"\s+" + DATE + r"\s+to\s+" + DATE, flags=_FLAGS)
    _date_field(f, "issue.open_date", "Issue opens", period, 1)
    _date_field(f, "issue.close_date", "Issue closes", period, 2)

    band = index.search(label("Price Range") + r"\s+" + RS + NUM + r"\s+to\s+" + RS + NUM, flags=_FLAGS)
    if band is not None:
        f.number("issue.price_band_low", "Price band floor", band, 1, unit="rupee_per_share", currency="INR")
        f.number("issue.price_band_high", "Price band cap", band, 2, unit="rupee_per_share", currency="INR")
    else:
        fixed = index.search(label("Issue Price") + r"\s+" + RS + NUM, flags=_FLAGS)
        f.number("issue.price_band_low", "Price band floor", fixed, 1, unit="rupee_per_share", currency="INR")
        f.number("issue.price_band_high", "Price band cap", fixed, 1, unit="rupee_per_share", currency="INR")

    f.number(
        "issue.employee_discount",
        "Employee discount per share",
        index.search(r"Discount\s+" + RS + NUM + r"\s+per\s+equity\s+share", flags=_FLAGS),
        1,
        unit="rupee_per_share",
        currency="INR",
        not_found="no employee discount stated",
    )
    f.number(
        "issue.face_value",
        "Face value per share",
        index.search(label("Face Value") + r"\s+" + RS + NUM, flags=_FLAGS),
        1,
        unit="rupee_per_share",
        currency="INR",
    )
    f.number(
        "issue.tick_size",
        "Tick size",
        index.search(label("Tick Size") + r"\s+" + RS + NUM, flags=_FLAGS),
        1,
        unit="rupee_per_share",
        currency="INR",
    )
    f.number(
        "issue.lot_size",
        "Bid lot (shares)",
        index.search(r"(?:Bid\s+Lot|Lot\s+size)\s+" + NUM + r"\s+Equity\s+Shares", flags=_FLAGS),
        1,
        unit="shares",
    )
    f.number(
        "issue.min_order_shares",
        "Minimum order (shares)",
        index.search(r"Minimum\s+Order\s+(?:Quantity|Size)\s+" + NUM + r"\s+Equity\s+Shares", flags=_FLAGS),
        1,
        unit="shares",
    )
    _text_field(f, "issue.brlms", "Book running lead managers", index.search(label("Book Running Lead Managers") + r"\s+(.+?)\s+Sponsor\s+Bank", flags=_FLAGS))
    _text_field(
        f,
        "issue.sponsor_banks",
        "Sponsor banks",
        index.search(label("Sponsor Bank") + r"\s+(.+?)\s+(?:Categories|Registrar|Sub\s*-?\s*categories)", flags=_FLAGS),
    )
    _issue_composition(f, index)


def _snapshot_from_print(index: TextIndex) -> SnapshotRecord | None:
    """NSE pages carry their own IST timestamp; the browser print header carries the URL."""
    raw = "\n".join(p.text for p in index.source.pages)
    stamp = re.search(r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s*\|\s*(\d{1,2}):(\d{2})\s*\(IST\)", raw)
    url = re.search(r"(https://www\.nseindia\.com/\S+?)(?:\s+\d+/\d+)?\s*$", raw, re.MULTILINE)
    if stamp is None:
        return None
    day = parse_date(stamp.group(1).replace(" ", "-"))
    if day is None:
        return None
    retrieved = datetime(day.year, day.month, day.day, int(stamp.group(2)), int(stamp.group(3)), tzinfo=IST)
    return SnapshotRecord(
        source_url=url.group(1) if url else "https://www.nseindia.com (issue information page)",
        retrieved_at=retrieved,
        entered_by="document: NSE page timestamp",
        caveat="Exchange page snapshot; values may change after this time.",
    )


def extract_issue_information(index: TextIndex, *, build_class: BuildClass = BuildClass.PUBLIC) -> ExtractionResult:
    f = FieldFactory(index=index, build_class=build_class)
    _common_issue_terms(f, index)
    f.number(
        "issue.max_retail_amount",
        "Maximum retail application amount",
        index.search(label("Maximum Subscription Amount for Retail Investor") + r'\s+"?' + RS + NUM, flags=_FLAGS),
        1,
        unit="rupee",
        currency="INR",
    )
    f.number(
        "issue.max_employee_amount",
        "Maximum employee application amount",
        index.search(label("Maximum Subscription Amount for Eligible Employee") + r'\s+"?' + RS + NUM, flags=_FLAGS),
        1,
        unit="rupee",
        currency="INR",
        not_found="no employee category",
    )
    f.number(
        "issue.max_bid_qty_qib",
        "Maximum QIB bid (shares)",
        index.search(label("Maximum Bid Quantity for QIB Investors") + r'\s+"?' + NUM, flags=_FLAGS),
        1,
        unit="shares",
    )
    f.number(
        "issue.max_bid_qty_nib",
        "Maximum NIB bid (shares)",
        index.search(label("Maximum Bid Quantity for NIB Investors") + r'\s+"?' + NUM, flags=_FLAGS),
        1,
        unit="shares",
    )
    _text_field(f, "issue.type", "Issue type", index.search(label("Issue Type") + r"\s+(.+?)\n", flags=re.IGNORECASE))
    _text_field(
        f,
        "issue.registrar",
        "Registrar to the issue",
        index.search(r"Name\s+of\s+the\s+Registrar\s+(.+?)\s*\n", flags=re.IGNORECASE),
    )
    return ExtractionResult(doc_id=index.doc_id, records=f.records, problems=f.problems, snapshot=_snapshot_from_print(index))


def extract_security_parameters(index: TextIndex, *, build_class: BuildClass = BuildClass.PUBLIC) -> ExtractionResult:
    f = FieldFactory(index=index, build_class=build_class)
    _common_issue_terms(f, index)

    board = index.search(r"\b(?:EQ\s*\((Mainboard)\)|(SME)\s+IPO|(Emerge))", flags=re.IGNORECASE)
    if board is None:
        f.missing("issue.board", "Exchange board", "board not stated")
    else:
        f.add("issue.board", "Exchange board", "mainboard" if board.group(1) else "sme", board)
    _text_field(
        f,
        "issue.registrar",
        "Registrar to the issue",
        index.search(r"Registrar\s+to\s+(?:the\s+)?Issue\s+(.+?)\s*\n", flags=re.IGNORECASE),
    )
    close = index.search(
        label("QIB and NIB Closure Date") + r"\s*&\s*Time\s+" + DATE + r"\s*\(upto\s+([\d:.]+\s*[AP]\.?\s*M\.?)\)",
        flags=_FLAGS,
    )
    _date_field(f, "issue.qib_nib_close_date", "QIB and NIB bids close", close, 1)
    if close is not None:
        f.add("issue.qib_nib_close_time", "QIB and NIB closing time (IST, 24-hour)", to_24h(close.group(2)), close, group=2)

    qib = index.search(r"\bQIB\s+Not\s+more\s+than\s+" + NUM + r"\s+Equity\s+Shares\s+\(Excluding\s+Anchor\s+portion\s+of\s+" + NUM, flags=_FLAGS)
    f.number("category.qib_net_shares", "QIB portion excluding anchor (shares, at most)", qib, 1, unit="shares")
    f.number("category.anchor_shares", "Anchor portion (shares)", qib, 2, unit="shares")
    f.number("category.nib_total_shares", "NIB portion (shares, at least)", index.search(r"NIB\s+\(Total\)\s+Not\s+less\s+than\s+" + NUM, flags=_FLAGS), 1, unit="shares")
    f.number("category.nib_big_shares", "NIB above ₹10 lakh (shares)", index.search(r"NIB\s+\(Above\s+10\s+Lakhs?\)\s+" + NUM, flags=_FLAGS), 1, unit="shares")
    f.number(
        "category.nib_small_shares",
        "NIB ₹2–10 lakh (shares)",
        index.search(r"NIB\s+\(between.{0,80}?\)\s+" + NUM + r"\s+Equity", flags=_FLAGS),
        1,
        unit="shares",
    )
    f.number("category.retail_shares", "Retail portion (shares, at least)", index.search(r"\bRetail\s+Not\s+less\s+than\s+" + NUM, flags=_FLAGS), 1, unit="shares")
    f.number(
        "category.employee_shares",
        "Employee reservation (shares, up to)",
        index.search(r"Eligible\s+Employee\s+Up\s+to\s+" + NUM, flags=_FLAGS),
        1,
        unit="shares",
        not_found="no employee category",
    )
    f.number(
        "category.net_offer_shares",
        "Net offer excluding anchor (shares)",
        index.search(r"Total\s+Issue\s+Size\s+\(1\+2\+3\+4\)\s+" + NUM, flags=_FLAGS),
        1,
        unit="shares",
    )
    f.number(
        "category.basis_price",
        "Price used for the category table",
        index.search(r"calculated\s+at\s+the\s+Higher\s+end\s+of\s+the\s+Price\s+Band\s+of\s+" + RS + NUM, flags=_FLAGS),
        1,
        unit="rupee_per_share",
        currency="INR",
    )
    max_qib = index.search(r"\bQIB\s+" + NUM + r"\s+Equity\s+shares\s+" + RS + NUM, flags=_FLAGS)
    f.number("issue.max_bid_qty_qib", "Maximum QIB bid (shares)", max_qib, 1, unit="shares")
    f.number("issue.max_bid_value_qib", "Maximum QIB bid value", max_qib, 2, unit="rupee", currency="INR")
    max_nib = index.search(r"\bNIB\s+" + NUM + r"\s+Equity\s+shares\s+" + RS + NUM, flags=_FLAGS)
    f.number("issue.max_bid_qty_nib", "Maximum NIB bid (shares)", max_nib, 1, unit="shares")
    f.number("issue.max_bid_value_nib", "Maximum NIB bid value", max_nib, 2, unit="rupee", currency="INR")

    irrevocable = index.search(r"shall\s+neither\s+withdraw\s+nor\s+lower\s+the\s+size\s+of\s+their\s+bids\s+at\s+any\s+stage", flags=_FLAGS)
    if irrevocable is None:
        f.missing("rule.qib_nib_bids_irrevocable", "QIB and NIB bids cannot be withdrawn or lowered", "statement not found")
    else:
        f.add("rule.qib_nib_bids_irrevocable", "QIB and NIB bids cannot be withdrawn or lowered", True, irrevocable)
    return ExtractionResult(doc_id=index.doc_id, records=f.records, problems=f.problems)
