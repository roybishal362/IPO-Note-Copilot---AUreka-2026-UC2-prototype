"""Red herring prospectus: section locator and the search helpers every RHP extractor shares.

Locators rely on the section titles that SEBI's ICDR Regulations make every offer document use, never on
one issuer's page numbers. The table of contents gives printed page numbers; they are mapped to PDF pages
through the printed numbering found on the pages themselves, and each hit is verified by finding the title
near the top of the target page. Sections the contents page does not list are found by scanning page tops.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ipo_note.extract.base import TextIndex
from ipo_note.extract.periods import Period, fiscal_months
from ipo_note.parse.numbers import parse_number
from ipo_note.parse.pdf_text import PdfText

NUM = r"([\d,]+(?:\.\d+)?)"
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
LONG_DATE = rf"({MONTH}\s+\d{{1,2}},\s*\d{{4}})"
FLAGS = re.IGNORECASE | re.DOTALL

SECTION_TITLES: dict[str, tuple[str, ...]] = {
    "risk_factors": ("RISK FACTORS",),
    "the_offer": ("THE OFFER", "THE ISSUE"),
    "summary_financial_information": ("SUMMARY FINANCIAL INFORMATION", "SUMMARY OF FINANCIAL INFORMATION", "SUMMARY OF RESTATED FINANCIAL INFORMATION"),
    "general_information": ("GENERAL INFORMATION",),
    "capital_structure": ("CAPITAL STRUCTURE",),
    "objects_of_the_offer": ("OBJECTS OF THE OFFER", "OBJECTS OF THE ISSUE"),
    "basis_for_offer_price": ("BASIS FOR OFFER PRICE", "BASIS FOR ISSUE PRICE", "BASIS OF OFFER PRICE", "BASIS OF ISSUE PRICE"),
    "industry_overview": ("INDUSTRY OVERVIEW",),
    "our_business": ("OUR BUSINESS",),
    "history": ("HISTORY AND CERTAIN CORPORATE MATTERS", "HISTORY AND CORPORATE STRUCTURE"),
    "our_management": ("OUR MANAGEMENT",),
    "our_promoters": ("OUR PROMOTERS AND PROMOTER GROUP", "OUR PROMOTER AND PROMOTER GROUP"),
    "restated_financials": (
        "RESTATED CONSOLIDATED FINANCIAL STATEMENTS",
        "RESTATED CONSOLIDATED FINANCIAL INFORMATION",
        "RESTATED STANDALONE FINANCIAL STATEMENTS",
        "RESTATED STANDALONE FINANCIAL INFORMATION",
        "RESTATED FINANCIAL INFORMATION",
        "RESTATED FINANCIAL STATEMENTS",
    ),
    "other_financial_information": ("OTHER FINANCIAL INFORMATION",),
    "mdna": ("MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION AND RESULTS OF OPERATIONS",),
    "capitalisation": ("CAPITALISATION STATEMENT", "CAPITALIZATION STATEMENT"),
    "indebtedness": ("FINANCIAL INDEBTEDNESS",),
    "litigation": ("OUTSTANDING LITIGATION AND MATERIAL DEVELOPMENTS",),
    "approvals": ("GOVERNMENT AND OTHER APPROVALS",),
    "regulatory_disclosures": ("OTHER REGULATORY AND STATUTORY DISCLOSURES",),
    "terms_of_offer": ("TERMS OF THE OFFER", "TERMS OF THE ISSUE"),
    "offer_structure": ("OFFER STRUCTURE", "ISSUE STRUCTURE"),
    "offer_procedure": ("OFFER PROCEDURE", "ISSUE PROCEDURE"),
}
REQUIRED_SECTIONS = ("the_offer", "capital_structure", "basis_for_offer_price", "our_management", "litigation", "objects_of_the_offer")
_SHORT_TITLE = 20  # titles up to this length must fill a whole line; longer ones may sit inside a longer heading


def normalise_title(text: str) -> str:
    text = text.upper().replace("’", "'").replace("‘", "'")
    text = re.sub(r"^\s*SECTION\s+[IVXLC]+\s*[-–—:]*\s*", "", text)
    text = re.sub(r"[.\s]+\d{0,4}\s*$", "", text)
    return re.sub(r"\s+", " ", text).strip(" -–—:")


def section_key(title: str) -> str | None:
    norm = normalise_title(title)
    for key, titles in SECTION_TITLES.items():
        if any(norm == t or (len(t) > _SHORT_TITLE and norm.startswith(t)) for t in titles):
            return key
    return None


@dataclass(frozen=True)
class SectionSpan:
    key: str
    title: str
    start_pdf: int
    end_pdf: int
    printed_start: str | None
    method: str  # contents page, verified | contents page, verified one page off | contents page | page-top scan


@dataclass
class SectionMap:
    spans: dict[str, SectionSpan]
    toc_pdf_page: int | None
    problems: list[str] = field(default_factory=list)

    def pages(self, key: str) -> range | None:
        span = self.spans.get(key)
        return range(span.start_pdf, span.end_pdf + 1) if span else None


def parse_contents(pdf: PdfText) -> tuple[int | None, list[tuple[str, int]]]:
    """Entries ('CAPITAL STRUCTURE', 106) from the contents page(s), joining titles that wrap."""
    entry = re.compile(r"^(.*?\S)\s*\.{3,}\s*(\d{1,4})\s*$")
    for number in range(1, min(pdf.page_count, 20) + 1):
        text = pdf.page(number).text
        headed = "TABLE OF CONTENTS" in text.upper() or re.search(r"(?m)^\s*(?:CONTENTS|INDEX)\s*$", text) is not None
        leaders = sum(1 for line in text.split("\n") if entry.match(line.strip()))
        if not headed and leaders < 5:
            continue
        entries: list[tuple[str, int]] = []
        page = number
        while page <= pdf.page_count:
            found_here = 0
            carry = ""
            for line in pdf.page(page).text.split("\n"):
                stripped = line.strip()
                match = entry.match(stripped)
                if match:
                    entries.append(((carry + " " + match.group(1)).strip(), int(match.group(2))))
                    carry = ""
                    found_here += 1
                elif re.match(r"^SECTION\s+[IVXLC]+\b", stripped, re.IGNORECASE):
                    carry = ""  # a group heading ("SECTION III - INTRODUCTION"), not the start of a wrapped title
                elif stripped and stripped.upper() == stripped and "TABLE OF CONTENTS" not in stripped.upper() and not stripped.isdigit():
                    carry = (carry + " " + stripped).strip()
            if found_here == 0 or page - number >= 2:
                break
            page += 1
        return number, entries
    return None, []


def _is_heading(line: str) -> bool:
    """Headings are set in capitals; running text ("derived from our Restated Financial Information") is not."""
    letters = [c for c in line if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) >= 0.8 * len(letters)


def title_near_top(pdf: PdfText, pdf_page: int, titles: tuple[str, ...]) -> bool:
    """The title fills a line (or two or three wrapped lines) among the first eight lines of the page. A long title
    may also sit inside a longer heading line ("FINANCIAL INFORMATION - RESTATED FINANCIAL STATEMENTS"), but never
    inside a sentence of running text."""
    if not 1 <= pdf_page <= pdf.page_count:
        return False
    raw = [ln for ln in pdf.page(pdf_page).text.split("\n") if ln.strip()][:8]
    lines = [normalise_title(ln) for ln in raw]
    candidates = set(lines)
    for i in range(len(lines)):
        candidates.add(" ".join(lines[i : i + 2]))
        candidates.add(" ".join(lines[i : i + 3]))
    headings = " ".join(normalise_title(ln) for ln in raw if _is_heading(ln))
    return any(t in candidates or (len(t) > _SHORT_TITLE and t in headings) for t in titles)


def locate_sections(pdf: PdfText) -> SectionMap:
    toc_page, entries = parse_contents(pdf)
    printed_to_pdf = {int(p.printed_page): p.pdf_page for p in pdf.pages if p.printed_page and p.printed_page.isdigit()}
    starts: list[tuple[int, str, str, str | None, str]] = []  # (pdf page, key or '', title, printed, method)
    problems: list[str] = []
    for title, printed in entries:
        key = section_key(title) or ""
        pdf_page = printed_to_pdf.get(printed)
        if pdf_page is None:
            if key:
                problems.append(f"contents lists '{title}' on printed page {printed}, which has no matching PDF page")
            continue
        titles = SECTION_TITLES.get(key, (normalise_title(title),))
        method = "contents page, verified"
        if not title_near_top(pdf, pdf_page, titles):
            near = next((p for p in (pdf_page - 1, pdf_page + 1) if title_near_top(pdf, p, titles)), None)
            if near is not None:
                pdf_page, method = near, "contents page, verified one page off"
            else:
                method = "contents page"
        starts.append((pdf_page, key, title, str(printed), method))
    found = {s[1] for s in starts if s[1]}
    first_body = (toc_page or 0) + 1
    for key, titles in SECTION_TITLES.items():
        if key in found:
            continue
        for number in range(first_body, pdf.page_count + 1):
            if title_near_top(pdf, number, titles):
                starts.append((number, key, titles[0], pdf.page(number).printed_page, "page-top scan"))
                break
    starts.sort(key=lambda s: (s[0], s[1] == ""))
    spans: dict[str, SectionSpan] = {}
    for i, (pdf_page, key, title, printed_text, method) in enumerate(starts):
        if not key or key in spans:
            continue
        following = [s[0] for s in starts[i + 1 :] if s[0] > pdf_page]
        end = (following[0] - 1) if following else pdf.page_count
        spans[key] = SectionSpan(key=key, title=normalise_title(title), start_pdf=pdf_page, end_pdf=max(end, pdf_page), printed_start=printed_text, method=method)
    for key in REQUIRED_SECTIONS:
        if key not in spans:
            problems.append(f"section not found: {SECTION_TITLES[key][0].title()}")
    return SectionMap(spans=spans, toc_pdf_page=toc_page, problems=problems)


# ---------------------------------------------------------------------------------------------- helpers


def bounds(index: TextIndex, sections: SectionMap, key: str) -> tuple[int, int]:
    """Text offsets of a section; the whole document when the section was not found."""
    span = sections.spans.get(key)
    if span is None:
        return 0, len(index.text)
    return index.starts[span.start_pdf - 1], index.page_end(span.end_pdf)


def search(index: TextIndex, pattern: str, start: int, end: int, flags: int = FLAGS) -> re.Match[str] | None:
    return re.compile(pattern, flags).search(index.text, start, end)


def search_sections(index: TextIndex, sections: SectionMap, pattern: str, keys: tuple[str, ...], flags: int = FLAGS) -> re.Match[str] | None:
    """First match in the listed sections, in order, then anywhere in the document."""
    for key in keys:
        if key in sections.spans:
            match = search(index, pattern, *bounds(index, sections, key), flags)
            if match is not None:
                return match
    return re.compile(pattern, flags).search(index.text)


def value(raw: str) -> Decimal | None:
    parsed = parse_number(raw.replace("*", "").strip())
    return parsed.value if parsed.ok else None


def is_null_token(raw: str) -> bool:
    """The document prints a dash, NA or Nil in the cell (a stated absence, not a reading failure)."""
    return parse_number(raw.replace("*", "").strip()).kind.value == "null"


def period_label(day: date) -> str:
    if (day.month, day.day) == (3, 31):
        return Period(end=day, kind="fiscal_year", months=12).label
    return Period(end=day, kind="stub", months=fiscal_months(day)).label


def squash_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def name_key(name: str) -> str:
    """Comparable form of a person or entity name: case, punctuation, curly quotes and spacing ignored."""
    text = name.lower().replace("’", "'").replace("‘", "'")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()
