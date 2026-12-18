"""The issuer's own account of itself, as the offer document prints it.

The investment-committee note needs the business, the strengths and strategies the issuer claims, the risk factors
it puts first and what its industry report says about the Indian market. None of these is a number, so none can be
checked against another source; the safe way to carry them into the note is to quote them, cut at a paragraph or a
sentence end, each with its page. That is all this module does: it writes no words of its own.

* Business overview: the first paragraphs under "Overview" in "Our Business" (figure captions and disclaimers left out).
* Strengths and strategies: the headings under "Our (Competitive) Strengths" and "Our (Business) Strategies".
* Risk factors: the first ten numbered headings of "Risk Factors", in the order the issuer gives them.
* Industry outlook: sentences in "Industry Overview" that state growth for the Indian market (a CAGR, "expected to
  grow", ...), and the title of the industry report the section comes from, with whether the issuer paid for it.

Headings are told from text by their bold face (`bold_lines`), which every offer document uses for them; a document
whose fonts do not say falls back to the shape of the line, and the records say so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from ipo_note.extract.base import FieldFactory, TextIndex
from ipo_note.extract.rhp_sections import SectionMap
from ipo_note.parse.pdf_text import line_key
from ipo_note.records import ExtractionMethod

Kind = Literal["heading", "para", "table"]
_PAGE_NUMBER = re.compile(r"^\s*(?:page\s*)?(?:\d{1,4}|[ivxlc]{1,6})\s*$", re.IGNORECASE)
_NUMBERED = re.compile(r"^\s*(\d{1,3})\.\s+(?=[A-Z“\"(])")
_BULLET = re.compile(r"^\s*(?:[•●▪■◦\-–]|\(?[a-z]\)|\(?[ivx]{1,4}\)|\d{1,2}\))\s+")
# a sentence end, maybe with a closing quote, or followed by a footnote number ("operations.12"; never "79.60")
_ENDS = re.compile(r"[.!?:;][”\"’')\]]*$|(?<!\d)[.!?:;][”\"’')\]]*\s*\d{1,2}$")
_TABLE_WORDS = re.compile(r"\b(particulars|fiscal|ended|as of|as at|amount|percentage|in ₹|₹ (?:million|crore|lakh)|"
                          r"\(%\)|sr\.? ?no|s\.? ?no)\b", re.IGNORECASE)
_LABEL = re.compile(r"^[A-Z][^:]{0,45}:\s+\S")  # "Domain Diversification: Battlefield Coverage" (a sub-sub-heading)
_FIGURE = re.compile(r"\b(?:image|figure|chart|graph|diagram|map|table|illustration)s?\s+(?:below|above|herein)\b|"
                     r"\bset (?:forth|out) below\b", re.IGNORECASE)
_DISCLAIMER = re.compile(r"forward[- ]looking|unless otherwise (?:indicated|stated|specified)|references in this "
                         r"section|for further (?:details|information), see|industry report titled|should be read",
                         re.IGNORECASE)
# a forecast: "estimated" alone sizes today's market ("an estimated ₹48 billion"), so only "estimated to" counts
_FORWARD = re.compile(r"\b(?:expected|projected|forecast(?:ed)?|poised|anticipated|likely|estimated\s+to|set\s+to|"
                      r"will\s+(?:grow|reach|rise|increase|expand|surge|cross|touch))\b", re.IGNORECASE)
_GROWTH = re.compile(r"\b(?:grow|growth|reach|rise|increase|surge|expand|CAGR)\b", re.IGNORECASE)
_INDIA = re.compile(r"\bIndia(?:n|['’]s)?\b")
_LEAD_LABEL = re.compile(r"^[A-Z][A-Za-z &/-]{2,30}:\s+(?=[A-Z])")  # "Market growth: The ..." -> "The ..."
_CROSS_REFERENCE = re.compile(r"\bon pages?\s+\d|[“”]|^see\b", re.IGNORECASE)
_TABLE_ROW = re.compile(r"^(?:total|sub-?total|percentage|particulars|revenue from|of which|no\.?\s+of|number of)\b",
                        re.IGNORECASE)
_NOT_PROSE = re.compile(r"\b(?:Figure|Exhibit|Chart|Table)\s*\d|\bSource\s*:|US\$\s*(?:Billion|Million)s\b",
                        re.IGNORECASE)
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "Rs.", "No.", "Nos.", "approx.", "Pvt.", "Ltd.", "Co.", "Inc.", "viz.",
                  "U.S.", "U.K.", "Mr.", "Ms.", "Dr.", "vs.", "St.")

OVERVIEW_TITLE = re.compile(r"^(?:business\s+|company\s+)?overview\.?$", re.IGNORECASE)
STRENGTHS_TITLE = re.compile(r"^(?:our\s+)?(?:(?:key|principal|core|competitive|business)\s+)*strengths\.?$",
                             re.IGNORECASE)
STRATEGIES_TITLE = re.compile(r"^(?:our\s+)?(?:(?:key|business|growth|principal|corporate)\s+)*strateg(?:y|ies)\.?$",
                              re.IGNORECASE)
MAX_RISKS = 10
MAX_ITEMS = 10
MAX_OUTLOOK = 4


@dataclass(frozen=True)
class Line:
    page: int
    start: int  # offsets in the index text, for the citation
    end: int
    text: str
    bold: bool


@dataclass
class Block:
    kind: Kind
    lines: list[Line] = field(default_factory=list)

    @property
    def text(self) -> str:
        return join_lines([ln.text for ln in self.lines])

    @property
    def start(self) -> int:
        return self.lines[0].start

    @property
    def end(self) -> int:
        return self.lines[-1].end


def join_lines(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        out = ln if not out else (out + ln if out.endswith("-") and ln[:1].islower() else f"{out} {ln}")
    return re.sub(r"\s{2,}", " ", out)


def _caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 4 and sum(c.isupper() for c in letters) >= 0.85 * len(letters)


_CELL = re.compile(r"[(\-–]?[₹$]?\s?[\d,]+(?:\.\d+)?%?[)]?|\(?[PE]\)|-|–|NA|N\.A\.?|Nil")
_HEADER_ROW = re.compile(r"^(?:particulars|s\.?\s?no\.?|sr\.?\s?no\.?)(?:\s|$)", re.IGNORECASE)


def _tabley(text: str) -> bool:
    """A row of a table: mostly figures, a header row ("Particulars Fiscal 2026 ..."), or a label followed by two or
    more figures ("Share of revenue (%) 84.10 81.30"). Prose never ends in two figures in a row."""
    tokens = text.split()
    if not tokens:
        return False
    cells = [bool(_CELL.fullmatch(tok)) and not tok.endswith(",") for tok in tokens]  # "March 31, 2025" is prose
    trailing = len(cells) - (max((i for i, c in enumerate(cells) if not c), default=-1) + 1)
    return sum(cells) / len(tokens) >= 0.5 or bool(_HEADER_ROW.match(text)) or (trailing >= 2 and len(tokens) >= 3)


def _is_title(text: str) -> bool:
    """A section title the reader looks for: it is a block of its own, never the start of the heading after it."""
    text = text.strip()
    return any(t.match(text) for t in (OVERVIEW_TITLE, STRENGTHS_TITLE, STRATEGIES_TITLE))


# ------------------------------------------------------------------------------------------------ lines


def section_lines(index: TextIndex, sections: SectionMap, key: str, bold: dict[int, frozenset[str]] | None,
                  *, max_pages: int | None = None) -> tuple[list[Line], bool]:
    """The section's lines, without page numbers. The flag says whether the fonts told which lines are bold."""
    pages = sections.pages(key)
    if pages is None:
        return [], False
    if max_pages is not None:
        pages = range(pages.start, min(pages.stop, pages.start + max_pages))
    lines: list[Line] = []
    any_bold = False
    for p in pages:
        bold_here = (bold or {}).get(p, frozenset())
        any_bold = any_bold or bool(bold_here)
        offset = index.starts[p - 1]
        chunk = index.text[offset : index.page_end(p)]
        pos = 0
        for raw in chunk.split("\n"):
            start = offset + pos
            pos += len(raw) + 1
            text = raw.strip()
            if not text or _PAGE_NUMBER.match(text):
                continue
            lines.append(Line(p, start, start + len(raw), text, line_key(text) in bold_here))
    if not any_bold:  # the fonts do not say: read the headings from the shape of the lines
        lines = _shape_headings(lines)
    return lines, any_bold


def _typical_width(lines: list[Line]) -> int:
    widths = sorted(len(ln.text) for ln in lines)
    return widths[int(len(widths) * 0.9)] if widths else 100


def _shape_headings(lines: list[Line]) -> list[Line]:
    """Without font information: a numbered heading runs to its first sentence end; any other heading is a short line
    that starts with a capital, ends without punctuation, follows the end of a paragraph and is followed by one."""
    width = _typical_width(lines)
    out: list[Line] = []
    in_numbered = False
    for i, ln in enumerate(lines):
        prev = out[-1] if out else None
        nxt = lines[i + 1].text if i + 1 < len(lines) else ""
        if _NUMBERED.match(ln.text) and (prev is None or prev.bold or _ENDS.search(prev.text)
                                          or len(prev.text) < 0.8 * width):
            in_numbered = True
        heading = in_numbered
        if in_numbered and _ENDS.search(ln.text) and ln.text.rstrip().endswith("."):
            in_numbered = False
        if not heading:
            heading = (len(ln.text) < 0.9 * width and ln.text[:1].isupper() and not re.search(r"[.,;:]$", ln.text)
                       and (prev is None or prev.bold or bool(_ENDS.search(prev.text)) or _tabley(prev.text))
                       and (nxt[:1].isupper() or nxt[:1].isdigit()) and not _tabley(ln.text))
        out.append(Line(ln.page, ln.start, ln.end, ln.text, heading))
    return out


def build_blocks(lines: list[Line]) -> list[Block]:
    """Headings (bold lines run together), paragraphs (ended by a short line that ends a sentence) and tables."""
    width = _typical_width(lines)
    blocks: list[Block] = []
    current: Block | None = None
    for ln in lines:
        numbered = bool(_NUMBERED.match(ln.text))
        kind: Kind = "table" if _tabley(ln.text) and not numbered else ("heading" if ln.bold else "para")
        new = current is None or current.kind != kind
        if not new and current is not None and kind == "heading":
            last = current.lines[-1].text
            new = numbered or _caps(last) != _caps(ln.text) or _is_title(last) or _is_title(ln.text)
        if not new and current is not None and kind == "para":
            last = current.lines[-1].text
            title = len(last) < 0.6 * width and not _ENDS.search(last) and ln.text[:1].isupper()  # a chart title
            new = bool(_BULLET.match(ln.text)) or title or (bool(_ENDS.search(last)) and len(last) < 0.9 * width)
        if new:
            current = Block(kind)
            blocks.append(current)
        assert current is not None
        current.lines.append(ln)
    return blocks


# ------------------------------------------------------------------------------------------------ sentences


@dataclass(frozen=True)
class Span:
    text: str
    start: int
    end: int


def sentences(block: Block) -> list[Span]:
    """The block's sentences, each with offsets in the index text (for its citation)."""
    text, offsets = "", list[int]()
    for ln in block.lines:
        piece = ln.text.strip()
        if not piece:
            continue
        if text:
            text += " "
            offsets.append(offsets[-1])
        lead = len(ln.text) - len(ln.text.lstrip())
        for j in range(len(piece)):
            offsets.append(ln.start + lead + j)
        text += piece
    out: list[Span] = []
    begin = 0
    for m in re.finditer(r"[.!?][”\"’')]*(?=\s+[A-Z“\"(•])", text):
        tail = text[max(begin, m.end() - 8) : m.end()]
        if any(tail.endswith(a) for a in _ABBREVIATIONS) or re.search(r"\b[A-Z]\.$", tail):
            continue
        sentence = text[begin : m.end()].strip()
        if sentence:
            first = begin + (len(text[begin:]) - len(text[begin:].lstrip()))
            out.append(Span(sentence, offsets[first], offsets[m.end() - 1] + 1))
        begin = m.end()
    rest = text[begin:].strip()
    if rest:
        first = begin + (len(text[begin:]) - len(text[begin:].lstrip()))
        out.append(Span(rest, offsets[first], offsets[-1] + 1))
    return out


def clip(text: str, limit: int) -> str:
    """At most `limit` characters, cut at the last sentence end that fits (or a word, with an ellipsis)."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    ends = [m.end() for m in re.finditer(r"[.!?][”\"’')]*(?=\s)", cut)]
    if ends and ends[-1] > limit * 0.4:
        return cut[: ends[-1]].strip()
    return cut.rsplit(" ", 1)[0].rstrip(",;:") + " …"


def _strip_marker(text: str) -> str:
    return _BULLET.sub("", _NUMBERED.sub("", text, count=1), count=1).strip()


# ------------------------------------------------------------------------------------------------ the parts


def _after_title(blocks: list[Block], title: re.Pattern[str]) -> int | None:
    for i, b in enumerate(blocks):
        if b.kind == "heading" and len(b.text.split()) <= 5 and title.match(b.text.strip()):
            return i
    return None


def overview(blocks: list[Block]) -> list[Block]:
    """Up to three paragraphs that open the business description, without disclaimers or figure captions."""
    at = _after_title(blocks, OVERVIEW_TITLE)
    picked: list[Block] = []
    total = 0
    for b in blocks[(at + 1) if at is not None else 0 :]:
        if b.kind == "heading":
            if at is not None or picked:
                break
            continue
        if b.kind != "para" or len(b.text) < 60 or _FIGURE.search(b.text) or b.text.rstrip().endswith(":"):
            continue
        if at is None and _DISCLAIMER.search(b.text):
            continue
        picked.append(b)
        total += len(b.text)
        if len(picked) == 3 or total > 1500:
            break
    return picked


def _listable(text: str) -> bool:
    """A heading a list item can be: a phrase that starts with a capital, not a cross-reference ("see 'Industry
    Overview' on page 231"), not a table's row or header, not a labelled sub-heading."""
    words = text.split()
    return (3 <= len(words) <= 40 and text[:1].isupper() and not _caps(text) and not _LABEL.match(text)
            and not _CROSS_REFERENCE.search(text) and not _TABLE_ROW.match(text)
            and len(_TABLE_WORDS.findall(text)) < 2 and not re.match(r"^(?:s\.? ?no|sr\.? ?no)\b", text, re.IGNORECASE))


def listed_headings(blocks: list[Block], title: re.Pattern[str], stop: re.Pattern[str] | None = None) -> list[Block]:
    """The headings under a title such as "Our Strengths", up to the next section-level heading."""
    at = _after_title(blocks, title)
    if at is None:
        return []
    out: list[Block] = []
    seen: set[str] = set()
    rest = blocks[at + 1 :]
    for i, b in enumerate(rest):
        if b.kind != "heading":
            continue
        text = _strip_marker(b.text)
        if _caps(b.text) or (stop is not None and stop.match(text)):
            break
        nxt = next((x for x in rest[i + 1 :] if x.kind != "heading"), None)
        if not _listable(text) or (nxt is not None and nxt.kind == "table") or line_key(text) in seen:
            continue  # a table's header or row set in bold is not an item of the list
        seen.add(line_key(text))
        out.append(b)
        if len(out) == MAX_ITEMS:
            break
    return out


def risk_headings(blocks: list[Block]) -> list[tuple[int, Block]]:
    """The numbered risk-factor headings in the issuer's order: (number, heading)."""
    out: list[tuple[int, Block]] = []
    for b in blocks:
        m = _NUMBERED.match(b.text) if b.kind == "heading" else None
        if m is None:
            continue
        number = int(m.group(1))
        if out and number != out[-1][0] + 1:
            continue  # a numbered heading out of sequence is not a risk factor (a list inside one)
        if not out and number != 1:
            continue
        out.append((number, b))
        if len(out) == MAX_RISKS:
            break
    return out


_SECTOR = re.compile(r"\b(?:market|industry|sector|segment|spending|expenditure|demand|procurement|exports?|imports?)\b",
                     re.IGNORECASE)
_MACRO = re.compile(r"\b(?:GDP|economy|economies|inflation)\b")


def outlook(blocks: list[Block]) -> list[Span]:
    """Forecasts for the Indian market, in the order printed: the issuer's own sector first, at most one sentence on
    the economy as a whole; tables, headings and past trends left out."""
    sector: list[Span] = []
    macro: list[Span] = []
    for s in _forecasts(blocks):
        (macro if _MACRO.search(s.text) and not _SECTOR.search(s.text) else sector).append(s)
    picked = sector[:MAX_OUTLOOK]
    if len(picked) < MAX_OUTLOOK and macro:
        picked.append(macro[0])
    return sorted(picked, key=lambda s: s.start)


def _forecasts(blocks: list[Block]) -> list[Span]:
    seen: set[str] = set()
    out: list[Span] = []
    for b in blocks:
        if b.kind != "para":
            continue
        for s in sentences(b):
            text = _LEAD_LABEL.sub("", _strip_marker(s.text))
            india = _INDIA.search(text)
            if not (60 <= len(text) <= 450) or india is None or india.start() > 60:
                continue  # about the Indian market: India is the subject, not a name in a list at the end
            if not (_FORWARD.search(text) and _GROWTH.search(text)):
                continue  # a forecast, not a past trend
            if _NOT_PROSE.search(text) or _tabley(text):
                continue
            key = line_key(text)[:60]
            if key in seen:
                continue
            seen.add(key)
            out.append(Span(text, s.start, s.end))
    return out


_REPORT = re.compile(r"report\s+titled\s+[“\"]([^”\"]{10,220})[”\"]", re.IGNORECASE)
_AGENCY = re.compile(r"(?:prepared|issued|published)\s+(?:and\s+issued\s+)?by\s+([A-Z][A-Za-z&.,()' -]{2,90}?"
                     r"(?:Private\s+Limited|Pvt\.?\s+Ltd\.?|Limited|LLP|Ltd\.?|Inc\.?|LLC))")


def industry_report(index: TextIndex, sections: SectionMap) -> tuple[re.Match[str], bool, str | None] | None:
    """The industry report the section is taken from: (the title as matched, paid for by the issuer, its author)."""
    for key in ("industry_overview", "our_business"):
        pages = sections.pages(key)
        if pages is None:
            continue
        start = index.starts[pages.start - 1]
        end = index.page_end(min(pages.stop - 1, pages.start + 2))
        m = _REPORT.search(index.text, start, end)
        if m is None:
            continue
        around = index.text[max(start, m.start() - 300) : min(end, m.end() + 900)]
        paid = bool(re.search(r"commissioned", around, re.IGNORECASE) and re.search(r"paid", around, re.IGNORECASE))
        agency = _AGENCY.search(around)
        return m, paid, re.sub(r"\s+", " ", agency.group(1)).strip() if agency else None
    return None


# ------------------------------------------------------------------------------------------------ records


def extract_narrative(f: FieldFactory, index: TextIndex, sections: SectionMap,
                      bold: dict[int, frozenset[str]] | None) -> None:
    """Add the narrative records. Each is the document's own text, cited; a part that is not found is recorded as
    missing with the reason, and the note says so in place."""
    business, fonts = section_lines(index, sections, "our_business", bold, max_pages=60)
    how = None if fonts else "headings read from the shape of the lines: the fonts do not mark bold"
    confidence = 0.95 if fonts else 0.8
    business_blocks = build_blocks(business)

    paragraphs = overview(business_blocks)
    for i, b in enumerate(paragraphs, 1):
        f.add("rhp.business_overview", "Business overview, as the offer document states it", clip(b.text, 1200), None,
              citation=index.cite(b.start, b.end), row_label=str(i), confidence=confidence, note=how,
              method=ExtractionMethod.TEXT)
    if not paragraphs:
        f.missing("rhp.business_overview", "Business overview", "no overview paragraph found in Our Business")

    for field_id, name, title, stop in (
        ("rhp.strengths", "Strength the issuer claims", STRENGTHS_TITLE, STRATEGIES_TITLE),
        ("rhp.strategies", "Strategy the issuer states", STRATEGIES_TITLE, STRENGTHS_TITLE),
    ):
        items = listed_headings(business_blocks, title, stop)
        for i, b in enumerate(items, 1):
            f.add(field_id, name, clip(_strip_marker(b.text), 300), None, citation=index.cite(b.start, b.end),
                  row_label=str(i), confidence=confidence, note=how, method=ExtractionMethod.TEXT)
        if not items:
            f.missing(field_id, name, "no headings found under that title in Our Business")

    risk_lines, risk_fonts = section_lines(index, sections, "risk_factors", bold, max_pages=30)
    risks = risk_headings(build_blocks(risk_lines))
    for number, b in risks:
        f.add("rhp.risk_factors", "Risk factor, as numbered in the offer document", clip(_strip_marker(b.text), 420),
              None, citation=index.cite(b.start, b.end), row_label=str(number),
              confidence=0.95 if risk_fonts else 0.8, method=ExtractionMethod.TEXT,
              note=None if risk_fonts else "headings read from the shape of the lines")
    if not risks:
        f.missing("rhp.risk_factors", "Risk factors", "no numbered risk factor found in Risk Factors")

    industry_lines, _ = section_lines(index, sections, "industry_overview", bold, max_pages=90)
    spans = outlook(build_blocks(industry_lines))
    for i, s in enumerate(spans, 1):
        f.add("rhp.industry_outlook", "Industry outlook for the Indian market, as the offer document states it",
              s.text, None, citation=index.cite(s.start, s.end), row_label=str(i), confidence=0.9,
              method=ExtractionMethod.TEXT)
    if not spans:
        f.missing("rhp.industry_outlook", "Industry outlook", "no growth statement about the Indian market found in "
                  "Industry Overview")

    report = industry_report(index, sections)
    if report is not None:
        m, paid, agency = report
        note = "; ".join(part for part in (
            "commissioned and paid for by the issuer" if paid else None, f"prepared by {agency}" if agency else None)
            if part)
        f.add("rhp.industry_report", "Industry report the offer document relies on", re.sub(r"\s+", " ", m.group(1)),
              m, group=1, confidence=0.95, note=note or None)
