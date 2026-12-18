"""Shared machinery for deterministic extractors: page-aware text search, boilerplate removal and citations."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from ipo_note.parse.numbers import parse_number
from ipo_note.parse.pdf_text import PageText, PdfText, squash
from ipo_note.records import (
    BuildClass,
    Citation,
    ExtractedFieldRecord,
    ExtractionMethod,
    FieldStatus,
    FieldValue,
)

_COUNTER = re.compile(r"(?:\bpage\s*)?\d{1,4}\s*(?:/|of)\s*\d{1,4}\s*$", re.IGNORECASE)


def boiler_key(line: str) -> str:
    """Only a trailing page counter ("3/6", "Page 3 of 9") is masked; numbers inside data lines are kept."""
    return _COUNTER.sub("#/#", line.strip())


def boilerplate_lines(pages: list[PageText], *, min_share: float = 0.6, head: int = 12, tail: int = 6) -> set[str]:
    """Lines repeated in the header or footer zone of most pages (letterheads, print headers, navigation bars).

    Data rows can repeat by coincidence, so a line counts only where it sits in the top or bottom zone of a
    page, and very short lines (single words such as "FUND") are never treated as boilerplate.
    """
    if len(pages) < 3:
        return set()
    counts: Counter[str] = Counter()
    for page in pages:
        lines = [ln for ln in page.text.split("\n") if ln.strip()]
        zone = lines[:head] + lines[-tail:]
        counts.update({boiler_key(ln) for ln in zone})
    threshold = max(2, int(len(pages) * min_share + 0.5))
    return {key for key, n in counts.items() if n >= threshold and len(key) >= 8}


@dataclass
class TextIndex:
    """A document's cleaned text joined across pages, with offsets mapped back to pages for citations."""

    doc_id: str
    source: PdfText
    text: str
    starts: list[int]
    removed: set[str] = field(default_factory=set)

    @classmethod
    def build(cls, doc_id: str, source: PdfText, *, drop_boilerplate: bool = True) -> "TextIndex":
        removed = boilerplate_lines(source.pages) if drop_boilerplate else set()
        chunks: list[str] = []
        starts: list[int] = []
        offset = 0
        for page in source.pages:
            kept = [ln for ln in page.text.split("\n") if boiler_key(ln) not in removed]
            chunk = "\n".join(kept) + "\n"
            starts.append(offset)
            chunks.append(chunk)
            offset += len(chunk)
        return cls(doc_id=doc_id, source=source, text="".join(chunks), starts=starts, removed=removed)

    def page_of(self, offset: int) -> int:
        low, high = 0, len(self.starts) - 1
        while low < high:
            mid = (low + high + 1) // 2
            if self.starts[mid] <= offset:
                low = mid
            else:
                high = mid - 1
        return low + 1

    def page_end(self, pdf_page: int) -> int:
        return self.starts[pdf_page] if pdf_page < len(self.starts) else len(self.text)

    def search(self, pattern: str | re.Pattern[str], *, flags: int = re.IGNORECASE) -> re.Match[str] | None:
        regex = re.compile(pattern, flags) if isinstance(pattern, str) else pattern
        return regex.search(self.text)

    def finditer(self, pattern: str | re.Pattern[str], *, flags: int = re.IGNORECASE):
        regex = re.compile(pattern, flags) if isinstance(pattern, str) else pattern
        return regex.finditer(self.text)

    def cite_value(self, match: re.Match[str], group: int = 0, *, context: int = 120) -> Citation:
        """Cite a captured value with some label context, kept on the page where the value itself is printed."""
        if group == 0:
            return self.cite(match.start(), match.end())
        value_start, value_end = match.span(group)
        page_start = self.starts[self.page_of(value_start) - 1]
        start = max(match.start(), page_start, value_start - context)
        newline = self.text.rfind("\n", start, value_start)
        if newline != -1 and value_start - newline > 12:
            start = max(start, newline + 1)
        return self.cite(start, value_end)

    def cite(self, start: int, end: int, *, max_len: int = 300) -> Citation:
        """Cite the matched span, cut at the end of its first page so the quote is really on that page."""
        pdf_page = self.page_of(start)
        end = min(end, self.page_end(pdf_page))
        quote = re.sub(r"\s+", " ", self.text[start:end]).strip()
        if len(quote) > max_len:
            quote = quote[: max_len - 1].rstrip() + "…"
        page = self.source.page(pdf_page)
        return Citation(document_id=self.doc_id, pdf_page=pdf_page, printed_page=page.printed_page, quote=quote)

    def verify_citation(self, citation: Citation) -> bool:
        if citation.pdf_page is None or not citation.quote:
            return False
        quote = citation.quote.rstrip("…").strip()
        return squash(quote) in squash(self.source.page(citation.pdf_page).text)


def record_key(field_id: str, period: str | None = None, row: str | None = None) -> str:
    """Dictionary key for a field value: 'rhp.pat@FY2026' or 'rhp.peers.pe#Data Patterns (India) Limited'."""
    key = field_id
    if period:
        key += f"@{period}"
    if row:
        key += f"#{row}"
    return key


@dataclass
class FieldFactory:
    """Builds field records for one document with consistent class, method and confidence."""

    index: TextIndex
    build_class: BuildClass
    method: ExtractionMethod = ExtractionMethod.TEXT
    records: dict[str, ExtractedFieldRecord] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def add(
        self,
        field_id: str,
        name: str,
        value: FieldValue,
        match: re.Match[str] | None,
        *,
        unit: str | None = None,
        currency: str | None = None,
        confidence: float = 0.98,
        note: str | None = None,
        group: int = 0,
        status: FieldStatus = FieldStatus.PENDING,
        placeholder: bool = False,
        citation: Citation | None = None,
        period: str | None = None,
        row_label: str | None = None,
        column_header: str | None = None,
        method: ExtractionMethod | None = None,
        key_by_row: bool = True,
    ) -> ExtractedFieldRecord:
        """Record one value. Values for several periods or table rows share a field id and differ by key.

        ``key_by_row=False`` keeps the row label on the record but keys it by period only, for fields that have one
        row per period (profit after tax, EBITDA): their key is then 'rhp.pat@FY2026'.
        """
        if match is not None and citation is None:
            citation = self.index.cite_value(match, group)
        stated_absent = value is None and status is FieldStatus.NOT_APPLICABLE
        if citation is not None and not self.index.verify_citation(citation):
            self.problems.append(f"{field_id}: quote not found on cited page {citation.pdf_page}")
            confidence = min(confidence, 0.5)
        record = ExtractedFieldRecord(
            field_id=field_id,
            name=name,
            value=value,
            unit=unit,
            currency=currency,
            citation=citation,
            method=method or self.method,
            evidence_confidence=confidence if value is not None or stated_absent else 0.0,
            placeholder_flag=placeholder,
            status=status if value is not None or stated_absent else FieldStatus.MISSING,
            build_class=self.build_class,
            note=note,
            period=period,
            row_label=row_label,
            column_header=column_header,
        )
        self.records[record_key(field_id, period, row_label if key_by_row else None)] = record
        return record

    def missing(self, field_id: str, name: str, note: str) -> ExtractedFieldRecord:
        return self.add(field_id, name, None, None, note=note)

    def number(
        self,
        field_id: str,
        name: str,
        match: re.Match[str] | None,
        group: int,
        *,
        unit: str,
        currency: str | None = None,
        not_found: str = "label not found in the document",
    ) -> ExtractedFieldRecord:
        if match is None:
            return self.missing(field_id, name, not_found)
        parsed = parse_number(match.group(group))
        if parsed.ok:
            return self.add(field_id, name, parsed.value, match, unit=unit, currency=currency, group=group)
        placeholder = parsed.kind.value == "placeholder"
        self.problems.append(f"{field_id}: unreadable value {match.group(group)!r} ({parsed.note})")
        return self.add(
            field_id,
            name,
            None,
            match,
            unit=unit,
            currency=currency,
            note=f"unreadable value: {parsed.note}",
            placeholder=placeholder,
            group=group,
        )


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(text: str) -> date | None:
    """Dates as printed in Indian filings: 15-Oct-2026, 15 Oct 2026, October 14, 2026, 14.10.2026."""
    text = text.strip()
    for pattern in (
        r"^(\d{1,2})[-\s]([A-Za-z]{3,9})[-\s,]+(\d{4})$",
        r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$",
        r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$",
    ):
        match = re.match(pattern, text)
        if not match:
            continue
        a, b, c = match.groups()
        try:
            if a.isdigit() and b.isdigit():
                return date(int(c), int(b), int(a))
            if a.isdigit():
                return date(int(c), _MONTHS[b[:3].lower()], int(a))
            return date(int(c), _MONTHS[a[:3].lower()], int(b))
        except (KeyError, ValueError):
            return None
    return None


def decimal_or_none(text: str | None) -> Decimal | None:
    if text is None:
        return None
    parsed = parse_number(text)
    return parsed.value if parsed.ok else None


def iso_timestamp(value: datetime) -> str:
    return value.isoformat(timespec="minutes")
