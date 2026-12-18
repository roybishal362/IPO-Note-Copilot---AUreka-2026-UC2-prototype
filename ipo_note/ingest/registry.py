"""Document registry: identify, classify and fingerprint every input before anything reads it for content.

Classification is content-first (what the document says it is), then file-name and folder hints. Anything
the rules cannot place is UNKNOWN and handled as restricted until a reviewer confirms it at gate G0. The
registry is append-only and keyed by SHA-256, so a changed file is a new document, never an overwrite.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ipo_note.extract.base import parse_date
from ipo_note.ingest import pii
from ipo_note.ingest.archive import sha256_file
from ipo_note.ingest.office import list_sheets, read_docx_text, read_pptx_text, read_visible_workbook
from ipo_note.parse.pdf_text import PdfText, extract_pdf_text
from ipo_note.records import BuildClass, DocType, DocumentRecord, now_ist

log = logging.getLogger(__name__)

SUPPORTED = {".pdf", ".docx", ".xlsx", ".pptx"}

BUILD_CLASS: dict[DocType, BuildClass] = {
    DocType.RHP: BuildClass.PUBLIC,
    DocType.DRHP: BuildClass.PUBLIC,
    DocType.PROSPECTUS: BuildClass.PUBLIC,
    DocType.NSE_ISSUE_INFO: BuildClass.PUBLIC,
    DocType.POST_ANCHOR_PARAMS: BuildClass.PUBLIC,
    DocType.ANCHOR_LETTER: BuildClass.PUBLIC,
    DocType.PRICE_BAND_AD: BuildClass.PUBLIC,
    DocType.MARKET_LINKS: BuildClass.PUBLIC,
    DocType.RATING_RATIONALE: BuildClass.LICENSED,
    DocType.INVESTMENT_POLICY: BuildClass.INTERNAL,
    DocType.EXPOSURE_REPORT: BuildClass.INTERNAL,
    DocType.REFERENCE_WORKING: BuildClass.RESTRICTED,
    DocType.REFERENCE_NOTE: BuildClass.RESTRICTED,
    DocType.GOVERNANCE: BuildClass.GOVERNANCE,
    DocType.UNKNOWN: BuildClass.UNKNOWN,
}

OWNER: dict[DocType, str] = {
    DocType.RHP: "Issuer and book running lead managers (offer document)",
    DocType.DRHP: "Issuer and book running lead managers (draft offer document)",
    DocType.PROSPECTUS: "Issuer and book running lead managers (prospectus)",
    DocType.NSE_ISSUE_INFO: "National Stock Exchange of India (web page)",
    DocType.POST_ANCHOR_PARAMS: "National Stock Exchange of India (security parameters)",
    DocType.ANCHOR_LETTER: "Issuer (letter to the stock exchanges)",
    DocType.PRICE_BAND_AD: "Issuer (newspaper advertisement)",
    DocType.MARKET_LINKS: "Bank reviewer (links to market-data pages)",
    DocType.RATING_RATIONALE: "Credit rating agency (licensed report)",
    DocType.INVESTMENT_POLICY: "Bank: investment policy (internal)",
    DocType.EXPOSURE_REPORT: "Bank: capital market exposure report (internal)",
    DocType.REFERENCE_WORKING: "Bank: reference IPO working (answer key)",
    DocType.REFERENCE_NOTE: "Bank: reference IC note (answer key)",
    DocType.GOVERNANCE: "Use-case owner (requirements)",
    DocType.UNKNOWN: "Unknown: confirm at gate G0",
}

SHORT: dict[DocType, str] = {
    DocType.RHP: "RHP",
    DocType.DRHP: "DRHP",
    DocType.PROSPECTUS: "PROS",
    DocType.NSE_ISSUE_INFO: "NSEINFO",
    DocType.POST_ANCHOR_PARAMS: "NSEPARAM",
    DocType.ANCHOR_LETTER: "ANCHOR",
    DocType.PRICE_BAND_AD: "AD",
    DocType.MARKET_LINKS: "LINKS",
    DocType.RATING_RATIONALE: "RATING",
    DocType.INVESTMENT_POLICY: "POLICY",
    DocType.EXPOSURE_REPORT: "EXPOSURE",
    DocType.REFERENCE_WORKING: "REFWORK",
    DocType.REFERENCE_NOTE: "REFNOTE",
    DocType.GOVERNANCE: "GOV",
    DocType.UNKNOWN: "DOC",
}

_VERSIONED = {
    DocType.RHP,
    DocType.DRHP,
    DocType.PROSPECTUS,
    DocType.PRICE_BAND_AD,
    DocType.NSE_ISSUE_INFO,
    DocType.POST_ANCHOR_PARAMS,
    DocType.RATING_RATIONALE,
}
_LONG_DATE = re.compile(r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s*\d{4})")


@dataclass(frozen=True)
class Classification:
    doc_type: DocType
    pack_label: str
    version_or_date: str | None
    basis: tuple[str, ...]
    needs_confirmation: bool


def pack_label_for(relative_path: str, first_text: str) -> str:
    marked = re.search(r"classification\s*[:\-]\s*(public|internal|confidential|restricted)", first_text, re.IGNORECASE)
    if marked:
        return f"Marked {marked.group(1).title()} in the document"
    lowered = relative_path.lower()
    if "internal" in lowered:
        return "Internal (pack folder label)"
    if "expected output" in lowered or "expected_output" in lowered:
        return "Restricted answer key (pack folder)"
    if "governance" in lowered:
        return "Governance document (pack folder)"
    return "Unmarked: Confidential by default unless confirmed public (Read Me)"


def _date_in_name(name: str) -> str | None:
    match = re.search(r"(\d{1,2})[._-](\d{1,2})[._-](\d{4})", name)
    if not match:
        return None
    parsed = parse_date(".".join(match.groups()))
    return parsed.isoformat() if parsed else None


def classify_pdf(name: str, relative_path: str, pdf: PdfText) -> Classification:
    first = "\n".join(p.text for p in pdf.pages[:3])
    head = first.upper()
    lowered_name = name.lower()
    basis: list[str] = []
    scanned_share = len(pdf.scanned_pages) / max(1, pdf.page_count)
    date_text: str | None = None
    doc_type = DocType.UNKNOWN
    confirm = False
    if "DRAFT RED HERRING PROSPECTUS" in head:
        doc_type, basis = DocType.DRHP, ["cover says 'Draft Red Herring Prospectus'"]
    elif "RED HERRING PROSPECTUS" in head and pdf.page_count >= 50:
        doc_type, basis = DocType.RHP, [f"cover says 'Red Herring Prospectus'; {pdf.page_count} pages"]
    elif re.search(r"\bPROSPECTUS\b", head) and pdf.page_count >= 50:
        doc_type, basis = DocType.PROSPECTUS, ["cover says 'Prospectus'"]
    elif "ANCHOR INVESTOR" in head and re.search(r"ALLOCAT", head) and pdf.page_count <= 30:
        doc_type, basis = DocType.ANCHOR_LETTER, ["text describes an allocation to anchor investors"]
    elif "ISSUE INFORMATION" in head and ("NSE" in head or "NATIONAL STOCK EXCHANGE" in head):
        # The NSE page also links to "Security Parameters", so it must be tested first.
        doc_type, basis = DocType.NSE_ISSUE_INFO, ["NSE 'Issue Information' page"]
    elif re.search(r"(?m)^\s*SECURITY PARAMETERS", head) or "POST ANCHOR" in head or "POST-ANCHOR" in head:
        stage = "post-anchor" if re.search(r"POST[\s-]?ANCHOR", head) else "stage not stated"
        doc_type, basis = DocType.POST_ANCHOR_PARAMS, [f"NSE 'Security Parameters' ({stage})"]
    elif "RATING RATIONALE" in head or re.search(r"\b(CRISIL|ICRA|CARE RATINGS|INDIA RATINGS)\b.{0,200}RATING", head, re.DOTALL):
        doc_type, basis = DocType.RATING_RATIONALE, ["text says 'Rating Rationale'"]
    elif "INVESTMENT POLICY" in head:
        doc_type, basis = DocType.INVESTMENT_POLICY, ["text says 'Investment Policy'"]
    elif scanned_share >= 0.5:
        confirm = True
        if re.search(r"price\s*band|advert|\bad\b|_ad_", lowered_name):
            doc_type, basis = DocType.PRICE_BAND_AD, ["scanned pages; file name indicates a price-band advertisement"]
        elif re.search(r"polic|investment", lowered_name):
            doc_type, basis = DocType.INVESTMENT_POLICY, ["scanned pages; file name indicates the investment policy"]
        else:
            basis = ["scanned pages and no identifying file name"]
    else:
        basis = ["no identifying text"]

    if doc_type in (DocType.RHP, DocType.DRHP, DocType.PROSPECTUS):
        dated = re.search(r"\bDated[:\s]+" + _LONG_DATE.pattern, first, re.IGNORECASE)
        date_text = dated.group(1) if dated else None
    elif doc_type is DocType.ANCHOR_LETTER:
        dated = re.search(r"\bDate[:\s]+" + _LONG_DATE.pattern, first)
        date_text = dated.group(1) if dated else None
    elif doc_type is DocType.NSE_ISSUE_INFO:
        stamp = re.search(r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s*\|\s*\d{1,2}:\d{2}\s*\(IST\)", "\n".join(p.text for p in pdf.pages))
        date_text = stamp.group(1) if stamp else None
    elif doc_type is DocType.RATING_RATIONALE:
        found = _LONG_DATE.search(first)
        date_text = found.group(1) if found else None
    if date_text is None:
        date_text = _date_in_name(name)
    if date_text:
        parsed = parse_date(date_text.replace(" ", "-") if re.match(r"^\d{1,2}\s+[A-Za-z]{3}\s+\d{4}$", date_text) else date_text)
        date_text = parsed.isoformat() if parsed else date_text
    if pdf.scanned_pages:
        basis.append(f"{len(pdf.scanned_pages)} of {pdf.page_count} pages are scanned images")
    return Classification(
        doc_type=doc_type,
        pack_label=pack_label_for(relative_path, first),
        version_or_date=date_text,
        basis=tuple(basis),
        needs_confirmation=confirm or doc_type is DocType.UNKNOWN,
    )


def classify_office(name: str, relative_path: str, suffix: str, text: str, sheet_names: list[str]) -> Classification:
    lowered = (name + " " + relative_path).lower()
    head = text[:4000].lower()
    basis: list[str] = []
    doc_type = DocType.UNKNOWN
    if suffix == ".docx":
        if re.search(r"problem.?statement|data.?document|read.?me", lowered):
            doc_type, basis = DocType.GOVERNANCE, ["requirements document (title)"]
        elif re.search(r"chittorgarh|investorgain|nseindia\.com", head) and len(text) < 5000:
            doc_type, basis = DocType.MARKET_LINKS, ["short document listing market-data links"]
        elif "expected output" in lowered or re.search(r"investment committee|ic note|ipo note", head):
            doc_type, basis = DocType.REFERENCE_NOTE, ["reference IC note (folder or heading)"]
    elif suffix == ".pptx":
        if "exposure" in head or "exposure" in lowered:
            doc_type, basis = DocType.EXPOSURE_REPORT, ["slide text mentions capital market exposure"]
    elif suffix == ".xlsx":
        if "expected output" in lowered or any("working" in s.lower() for s in sheet_names):
            doc_type, basis = DocType.REFERENCE_WORKING, ["reference workbook (folder or sheet names)"]
    if doc_type is DocType.UNKNOWN:
        basis = ["no rule matched"]
    return Classification(
        doc_type=doc_type,
        pack_label=pack_label_for(relative_path, text[:4000]),
        version_or_date=_date_in_name(name),
        basis=tuple(basis),
        needs_confirmation=doc_type in (DocType.UNKNOWN, DocType.REFERENCE_NOTE, DocType.REFERENCE_WORKING),
    )


@dataclass
class IngestedDocument:
    record: DocumentRecord
    path: Path
    pdf: PdfText | None = None


def link_versions(records: Iterable[DocumentRecord]) -> list[DocumentRecord]:
    """Later dated versions supersede earlier ones; same-date copies (e.g. two newspapers) corroborate.

    The links are worked out afresh from the records' types and dates, so a document that is reclassified or taken out
    at gate G0 leaves no link behind."""
    current = {r.doc_id: r.model_copy(update={"corroborates": (), "supersedes": None}) for r in records}
    groups: dict[DocType, list[DocumentRecord]] = defaultdict(list)
    for record in current.values():
        if record.doc_type in _VERSIONED:
            groups[record.doc_type].append(record)
    for doc_type, group in groups.items():
        if len(group) < 2:
            continue
        dated = sorted(group, key=lambda r: (r.version_or_date or "", r.doc_id))
        for i, record in enumerate(dated):
            same = tuple(o.doc_id for o in dated if o.doc_id != record.doc_id and o.version_or_date == record.version_or_date)
            earlier = [o for o in dated[:i] if o.version_or_date and record.version_or_date and o.version_or_date < record.version_or_date]
            update: dict[str, object] = {"corroborates": same}
            if earlier and doc_type is not DocType.RATING_RATIONALE:
                update["supersedes"] = earlier[-1].doc_id
            current[record.doc_id] = record.model_copy(update=update)
    return list(current.values())


class DocumentRegistry:
    """Append-only JSON registry stored with the run (private when bank data is involved)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._records: dict[str, DocumentRecord] = {}
        if path.is_file():
            for item in json.loads(path.read_text(encoding="utf-8")):
                record = DocumentRecord.model_validate(item)
                self._records[record.doc_id] = record

    @property
    def records(self) -> list[DocumentRecord]:
        return list(self._records.values())

    def get(self, doc_id: str) -> DocumentRecord:
        return self._records[doc_id]

    def by_type(self, doc_type: DocType) -> list[DocumentRecord]:
        return [r for r in self._records.values() if r.doc_type is doc_type]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [r.model_dump(mode="json") for r in self._records.values()]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def ingest_file(self, path: Path, root: Path, cache_dir: Path) -> IngestedDocument | None:
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED:
            log.info("skipped unsupported file type: %s", path.name)
            return None
        relative = path.relative_to(root).as_posix()
        sha = sha256_file(path)
        pdf: PdfText | None = None
        hidden = 0
        page_count = text_chars = None
        scanned = 0
        if suffix == ".pdf":
            pdf = extract_pdf_text(path, sha256=sha, cache_dir=cache_dir)
            cls = classify_pdf(path.name, relative, pdf)
            text = "\n".join(p.text for p in pdf.pages)
            page_count, text_chars, scanned = pdf.page_count, pdf.text_chars, len(pdf.scanned_pages)
        else:
            sheet_names: list[str] = []
            if suffix == ".docx":
                text = "\n".join(read_docx_text(path))
            elif suffix == ".pptx":
                slides = read_pptx_text(path)
                text = "\n".join("\n".join(s) for s in slides)
                page_count = len(slides)
            else:
                infos = list_sheets(path)
                sheet_names = [s.name for s in infos if s.visible]
                book = read_visible_workbook(path)
                hidden = len(book.skipped)
                if hidden:
                    log.info("%s: skipped %d hidden sheet(s) without reading them", path.name, hidden)
                text = "\n".join(
                    str(c.value) for cells in book.sheets.values() for c in cells.values() if c.value is not None
                )
                page_count = len(sheet_names)
            text_chars = len(text)
            cls = classify_office(path.name, relative, suffix, text, sheet_names)
        record = DocumentRecord(
            doc_id=f"{SHORT[cls.doc_type]}-{sha[:8]}",
            file_name=path.name,
            relative_path=relative,
            doc_type=cls.doc_type,
            pack_label=cls.pack_label,
            build_class=BUILD_CLASS[cls.doc_type],
            owner=OWNER[cls.doc_type],
            version_or_date=cls.version_or_date,
            sha256=sha,
            size_bytes=path.stat().st_size,
            ingested_at=now_ist(),
            page_count=page_count,
            text_chars=text_chars,
            scanned_pages=scanned,
            pii_hits=pii.scan(text),
            hidden_sheets_skipped=hidden,
            classification_basis=cls.basis,
            needs_confirmation=cls.needs_confirmation or BUILD_CLASS[cls.doc_type] is BuildClass.PUBLIC,
        )
        existing = self._records.get(record.doc_id)
        if existing is not None:
            record = existing  # same content already registered; keep the original record untouched
        else:
            self._records[record.doc_id] = record
        return IngestedDocument(record=record, path=path, pdf=pdf)

    def ingest_folder(self, folder: Path, cache_dir: Path) -> list[IngestedDocument]:
        documents = [
            doc
            for path in sorted(p for p in folder.rglob("*") if p.is_file())
            if (doc := self.ingest_file(path, folder, cache_dir)) is not None
        ]
        self.link_versions()
        return documents

    def link_versions(self) -> None:
        """Later dated versions supersede earlier ones; same-date copies (e.g. two newspapers) corroborate."""
        self._records = {r.doc_id: r for r in link_versions(self._records.values())}
