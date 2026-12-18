from pathlib import Path

from fixtures_text import ANCHOR_PAGES, NSE_ISSUE_PAGES
from helpers import PdfPage, write_docx, write_pdf, write_xlsx
from ipo_note.ingest.registry import DocumentRegistry
from ipo_note.records import BuildClass, DocType


def _pdf_from_text(path: Path, pages: list[str]) -> Path:
    return write_pdf(path, [PdfPage(lines=page.splitlines()) for page in pages])


def _pack(tmp_path: Path) -> Path:
    root = tmp_path / "pack"
    (root / "public").mkdir(parents=True)
    (root / "internal").mkdir()
    _pdf_from_text(root / "public" / "Issue Information - demo.pdf", NSE_ISSUE_PAGES)
    _pdf_from_text(root / "public" / "Anchor letter.pdf", ANCHOR_PAGES)
    write_pdf(root / "public" / "Demo_Price Band Ad_Paper1_28.10.2026.pdf", [PdfPage(image_only=True)] * 2)
    write_pdf(root / "public" / "Demo_Price Band Ad_Paper2_28.10.2026.pdf", [PdfPage(image_only=True)] * 2)
    write_pdf(root / "public" / "mystery.pdf", [PdfPage(lines=["Minutes of a meeting about canteen menus"])])
    write_xlsx(root / "internal" / "working.xlsx", [("IPO Working", "visible", {"A1": "Issue"}), ("HR", "hidden", {"A1": "x"})])
    write_docx(root / "internal" / "readme notes.docx", ["Read Me", "Classification: Internal"])
    (root / "public" / "ignored.txt").write_text("not a supported type", encoding="utf-8")
    return root


def test_registry_classifies_fingerprints_and_links_versions(tmp_path):
    root = _pack(tmp_path)
    registry = DocumentRegistry(tmp_path / "runs" / "registry.json")
    docs = registry.ingest_folder(root, tmp_path / "cache")
    assert len(docs) == 7  # the .txt file is skipped
    by_name = {r.file_name: r for r in registry.records}

    nse = by_name["Issue Information - demo.pdf"]
    assert nse.doc_type is DocType.NSE_ISSUE_INFO and nse.build_class is BuildClass.PUBLIC
    assert nse.version_or_date == "2026-11-02"  # from the page's own IST stamp
    assert nse.needs_confirmation  # public by folder only: a reviewer confirms at G0
    assert nse.doc_id.startswith("NSEINFO-") and nse.doc_id[-8:] == nse.sha256[:8]

    anchor = by_name["Anchor letter.pdf"]
    assert anchor.doc_type is DocType.ANCHOR_LETTER and anchor.version_or_date == "2026-11-03"

    ad1, ad2 = by_name["Demo_Price Band Ad_Paper1_28.10.2026.pdf"], by_name["Demo_Price Band Ad_Paper2_28.10.2026.pdf"]
    assert ad1.doc_type is DocType.PRICE_BAND_AD and ad1.scanned_pages == 2 and ad1.needs_confirmation
    assert ad1.version_or_date == "2026-10-28"
    assert ad1.corroborates == (ad2.doc_id,) and ad2.corroborates == (ad1.doc_id,)

    unknown = by_name["mystery.pdf"]
    assert unknown.doc_type is DocType.UNKNOWN and unknown.build_class is BuildClass.UNKNOWN and unknown.needs_confirmation

    working = by_name["working.xlsx"]
    assert working.doc_type is DocType.REFERENCE_WORKING and working.build_class is BuildClass.RESTRICTED
    assert working.hidden_sheets_skipped == 1

    governance = by_name["readme notes.docx"]
    assert governance.doc_type is DocType.GOVERNANCE and governance.pack_label == "Marked Internal in the document"


def test_registry_is_content_addressed_and_round_trips(tmp_path):
    root = _pack(tmp_path)
    path = tmp_path / "runs" / "registry.json"
    registry = DocumentRegistry(path)
    registry.ingest_folder(root, tmp_path / "cache")
    registry.save()
    first = {r.doc_id: r for r in registry.records}
    reloaded = DocumentRegistry(path)
    assert {r.doc_id for r in reloaded.records} == set(first)
    reloaded.ingest_folder(root, tmp_path / "cache")  # same bytes again: no new records, originals kept
    assert len(reloaded.records) == len(first)
    assert all(reloaded.get(i).ingested_at == r.ingested_at for i, r in first.items())


def test_later_dated_version_supersedes(tmp_path):
    root = tmp_path / "pack"
    root.mkdir()
    write_pdf(root / "Ad_Price Band_28.10.2026.pdf", [PdfPage(image_only=True)])
    write_pdf(root / "Ad_Price Band_30.10.2026.pdf", [PdfPage(image_only=True), PdfPage(image_only=True)])
    registry = DocumentRegistry(tmp_path / "r.json")
    registry.ingest_folder(root, tmp_path / "cache")
    old = next(r for r in registry.records if r.version_or_date == "2026-10-28")
    new = next(r for r in registry.records if r.version_or_date == "2026-10-30")
    assert new.supersedes == old.doc_id and old.supersedes is None
