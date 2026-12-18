"""PDF page text, printed page numbers, scanned-page detection and text location.

pypdfium2 reads the 554-page offer document in seconds. No classic OCR is used: scanned pages are
detected and routed to the vision reader (public documents only) or to reviewer entry.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

_LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"}
_SCANNED_CHAR_THRESHOLD = 40

# pdfium writes U+0002 where the page prints a hyphen ("E-MAIL", "31-Dec-29", "TRUSTEE LTD-A/C"). Any other control
# character is never text, only a gap between words; a tab and a line break are kept.
_HYPHEN_MARK = "\x02"
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_ROMAN = re.compile(r"^(?=[ivxlcdm]+$)m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$", re.IGNORECASE)
_INT_LINE = re.compile(r"^\s*(?:page\s*)?(\d{1,4})\s*$", re.IGNORECASE)


def normalise_text(text: str) -> str:
    """Stable form for search and quote checks: NFKC, ligatures expanded, line endings unified, pdfium's hyphen mark
    written as the hyphen it stands for, other control characters read as the gap they are. One character in, one
    character out, so the position of a quote on its page does not move."""
    for lig, repl in _LIGATURES.items():
        text = text.replace(lig, repl)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("­", "")
    return _CONTROL.sub(" ", text.replace(_HYPHEN_MARK, "-"))


def squash(text: str) -> str:
    """Whitespace-insensitive, case-insensitive form used to check that a quote really is on a page."""
    return re.sub(r"\s+", " ", normalise_text(text)).strip().lower()


CACHE_VERSION = 4  # 4: pdfium's hyphen mark and control characters are normalised (see normalise_text)


def usable_char_count(text: str) -> int:
    """Characters that carry meaning: not whitespace, not the U+FFFD glyphs of an unmapped font."""
    return sum(1 for ch in text if not ch.isspace() and ch != "�" and ch.isprintable())


@dataclass(frozen=True)
class PageText:
    pdf_page: int  # 1-based
    text: str
    char_count: int  # readable characters only (see usable_char_count)
    width: float
    height: float
    rotation: int
    image_count: int
    printed_page: str | None = None

    @property
    def is_scanned(self) -> bool:
        """An image page whose text layer is empty or unreadable (scans, image ads, garbled fonts)."""
        return self.char_count < _SCANNED_CHAR_THRESHOLD and self.image_count > 0


@dataclass(frozen=True)
class PageGap:
    """Printed numbering jumps: pages are probably missing (document-integrity exception)."""

    after_pdf_page: int
    expected_printed: int
    found_printed: int

    @property
    def missing_count(self) -> int:
        return self.found_printed - self.expected_printed


@dataclass
class PdfText:
    sha256: str
    pages: list[PageText]
    gaps: list[PageGap] = field(default_factory=list)
    duplicates: list[int] = field(default_factory=list)  # printed numbers that occur twice

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def scanned_pages(self) -> list[int]:
        return [p.pdf_page for p in self.pages if p.is_scanned]

    @property
    def text_chars(self) -> int:
        return sum(p.char_count for p in self.pages)

    def page(self, pdf_page: int) -> PageText:
        return self.pages[pdf_page - 1]

    def find(self, pattern: str | re.Pattern[str], *, pages: range | None = None) -> list[tuple[int, re.Match[str]]]:
        regex = re.compile(pattern, re.IGNORECASE) if isinstance(pattern, str) else pattern
        hits: list[tuple[int, re.Match[str]]] = []
        for page in self.pages:
            if pages is not None and page.pdf_page not in pages:
                continue
            for match in regex.finditer(page.text):
                hits.append((page.pdf_page, match))
        return hits

    def quote_on_page(self, quote: str, pdf_page: int) -> bool:
        """The anti-hallucination check: the cited words must appear on the cited page."""
        if not quote or not (1 <= pdf_page <= self.page_count):
            return False
        return squash(quote) in squash(self.page(pdf_page).text)

    def to_json(self) -> str:
        return json.dumps(
            {
                "sha256": self.sha256,
                "pages": [asdict(p) for p in self.pages],
                "gaps": [asdict(g) for g in self.gaps],
                "duplicates": self.duplicates,
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, payload: str) -> "PdfText":
        data = json.loads(payload)
        return cls(
            sha256=data["sha256"],
            pages=[PageText(**p) for p in data["pages"]],
            gaps=[PageGap(**g) for g in data["gaps"]],
            duplicates=list(data["duplicates"]),
        )


def _page_images(page: pdfium.PdfPage) -> int:
    return sum(1 for _ in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=2))


def _boundary_numbers(text: str) -> list[int]:
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    candidates: list[int] = []
    for line in lines[-3:] + lines[:2]:
        match = _INT_LINE.match(line)
        if match:
            candidates.append(int(match.group(1)))
    return candidates


def assign_printed_numbers(pages: list[PageText]) -> tuple[list[PageText], list[PageGap], list[int]]:
    """Infer printed page numbers from page footers/headers and detect jumps and repeats.

    Each candidate number implies an offset (pdf page minus printed page). The longest consistent runs
    decide the printed number; a positive jump in printed numbers between runs signals missing pages.
    """
    offsets: dict[int, set[int]] = {}
    for page in pages:
        offsets[page.pdf_page] = {page.pdf_page - n for n in _boundary_numbers(page.text) if 0 < n <= 5000}
    counts = Counter(o for s in offsets.values() for o in s)
    assigned: dict[int, int] = {}
    for page in pages:
        options = offsets[page.pdf_page]
        if not options:
            continue
        best = max(options, key=lambda o: (counts[o], -abs(o)))
        if counts[best] >= 3:  # an isolated number in a footer is not trusted
            assigned[page.pdf_page] = page.pdf_page - best
    gaps: list[PageGap] = []
    previous: tuple[int, int] | None = None
    seen: Counter[int] = Counter()
    for pdf_page in sorted(assigned):
        printed = assigned[pdf_page]
        seen[printed] += 1
        if previous is not None:
            prev_pdf, prev_printed = previous
            expected = prev_printed + (pdf_page - prev_pdf)
            if printed > expected:  # numbering jumped further than the pages between: pages are missing
                gaps.append(PageGap(after_pdf_page=prev_pdf, expected_printed=expected, found_printed=printed))
        previous = (pdf_page, printed)
    duplicates = sorted(n for n, c in seen.items() if c > 1)
    updated = [
        PageText(**{**asdict(p), "printed_page": str(assigned[p.pdf_page])}) if p.pdf_page in assigned else p
        for p in pages
    ]
    return updated, gaps, duplicates


def extract_pdf_text(path: Path, *, sha256: str, cache_dir: Path | None = None) -> PdfText:
    """Read every page's text once; cache by content hash (the cache is private document text)."""
    cache_file = cache_dir / f"{sha256}.pages.v{CACHE_VERSION}.json" if cache_dir else None
    if cache_file and cache_file.is_file():
        return PdfText.from_json(cache_file.read_text(encoding="utf-8"))

    pages: list[PageText] = []
    pdf = pdfium.PdfDocument(str(path))
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            try:
                textpage = page.get_textpage()
                try:
                    text = normalise_text(textpage.get_text_bounded())
                finally:
                    textpage.close()
                width, height = page.get_size()
                pages.append(
                    PageText(
                        pdf_page=index + 1,
                        text=text,
                        char_count=usable_char_count(text),
                        width=round(width, 2),
                        height=round(height, 2),
                        rotation=page.get_rotation(),
                        image_count=_page_images(page),
                    )
                )
            finally:
                page.close()
    finally:
        pdf.close()

    pages, gaps, duplicates = assign_printed_numbers(pages)
    result = PdfText(sha256=sha256, pages=pages, gaps=gaps, duplicates=duplicates)
    if cache_file:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(result.to_json(), encoding="utf-8")
    return result


def find_text_boxes(path: Path, pdf_page: int, needle: str) -> list[tuple[float, float, float, float]]:
    """Bounding boxes (left, bottom, right, top in PDF points) of ``needle`` on a page, for evidence highlights."""
    boxes: list[tuple[float, float, float, float]] = []
    pdf = pdfium.PdfDocument(str(path))
    try:
        page = pdf[pdf_page - 1]
        textpage = page.get_textpage()
        try:
            searcher = textpage.search(needle, match_case=False, match_whole_word=False)
            while (hit := searcher.get_next()) is not None:
                start, count = hit
                lefts, bottoms, rights, tops = [], [], [], []
                for i in range(start, start + count):
                    left, bottom, right, top = textpage.get_charbox(i)
                    if right > left and top > bottom:
                        lefts.append(left)
                        bottoms.append(bottom)
                        rights.append(right)
                        tops.append(top)
                if lefts:
                    boxes.append((min(lefts), min(bottoms), max(rights), max(tops)))
            searcher.close()
        finally:
            textpage.close()
            page.close()
    finally:
        pdf.close()
    return boxes


# ------------------------------------------------------------------------------------------- bold lines

BOLD_CACHE_VERSION = 1
_BOLD_NAMES = ("bold", "black", "heavy", "semibold", "demi")


def line_key(text: str) -> str:
    """A line's identity for matching across two readings of the same page: letters and digits only, lower case."""
    return re.sub(r"[^0-9a-z]+", "", normalise_text(text).lower())[:80]


def bold_lines(path: Path, pages: list[int] | range, *, sha256: str, cache_dir: Path | None = None
               ) -> dict[int, frozenset[str]]:
    """For each page asked for, the keys (`line_key`) of the lines set in a bold face: at least four in five of their
    letters. Offer documents set every heading in bold, so this tells a heading from a short line of text even when
    the heading ends with a full stop. The answer is cached beside the page text, by content hash."""
    wanted = sorted({p for p in pages if p >= 1})
    cache_file = cache_dir / f"{sha256}.bold.v{BOLD_CACHE_VERSION}.json" if cache_dir else None
    known: dict[int, list[str]] = {}
    if cache_file is not None and cache_file.is_file():
        known = {int(k): list(v) for k, v in json.loads(cache_file.read_text(encoding="utf-8")).items()}
    todo = [p for p in wanted if p not in known]
    if todo:
        pdf = pdfium.PdfDocument(str(path))
        try:
            for p in todo:
                known[p] = _bold_on_page(pdf, p) if p <= len(pdf) else []
        finally:
            pdf.close()
        if cache_file is not None:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps({str(k): v for k, v in sorted(known.items())}), encoding="utf-8")
    return {p: frozenset(known.get(p, ())) for p in wanted}


def _bold_on_page(pdf: pdfium.PdfDocument, pdf_page: int) -> list[str]:
    import ctypes

    page = pdf[pdf_page - 1]
    textpage = page.get_textpage()
    name = ctypes.create_string_buffer(256)
    flags = ctypes.c_int(0)
    faces: dict[tuple[bytes, int], bool] = {}
    out: list[str] = []
    try:
        chars: list[str] = []
        bold = letters = 0
        for i in range(textpage.count_chars()):
            ch = chr(pdfium_c.FPDFText_GetUnicode(textpage.raw, i))
            if ch in "\r\n":
                if ch == "\n":
                    if letters and bold * 5 >= letters * 4:
                        key = line_key("".join(chars))
                        if key:
                            out.append(key)
                    chars, bold, letters = [], 0, 0
                continue
            chars.append(ch)
            if not ch.isalpha():
                continue
            letters += 1
            weight = int(pdfium_c.FPDFText_GetFontWeight(textpage.raw, i))
            size = pdfium_c.FPDFText_GetFontInfo(textpage.raw, i, name, 256, ctypes.byref(flags))
            face = (name.raw[: max(0, size - 1)], weight)
            if face not in faces:
                lowered = face[0].decode("latin-1", "replace").lower()
                faces[face] = weight >= 600 or any(w in lowered for w in _BOLD_NAMES)
            bold += faces[face]
        if letters and bold * 5 >= letters * 4:
            key = line_key("".join(chars))
            if key:
                out.append(key)
    finally:
        textpage.close()
        page.close()
    return out
