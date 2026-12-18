"""Golden test on the real public exchange documents (needs the private data pack; skipped elsewhere)."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from ipo_note.extract.anchor import extract_anchor_letter
from ipo_note.extract.base import TextIndex
from ipo_note.extract.nse import extract_issue_information, extract_security_parameters
from ipo_note.ingest.registry import DocumentRegistry
from ipo_note.parse.pdf_text import extract_pdf_text
from ipo_note.records import DocType

pytestmark = pytest.mark.private
GOLD = json.loads((Path(__file__).parent / "tonbo_public.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def documents(private_settings, private_pack, tmp_path_factory):
    cache = private_settings.cache_root / "pages"
    registry = DocumentRegistry(tmp_path_factory.mktemp("reg") / "registry.json")
    registry.ingest_folder(private_pack, cache)
    found = {}
    for record in registry.records:
        if record.doc_type in (DocType.NSE_ISSUE_INFO, DocType.POST_ANCHOR_PARAMS, DocType.ANCHOR_LETTER):
            pdf = extract_pdf_text(private_pack / record.relative_path, sha256=record.sha256, cache_dir=cache)
            found[record.doc_type] = TextIndex.build(record.doc_id, pdf)
    assert len(found) == 3, "expected one issue page, one parameters page and one anchor letter"
    return found


def _expected(raw):
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        return date.fromisoformat(raw)
    try:
        return Decimal(raw)
    except Exception:  # noqa: BLE001 - plain text value
        return raw


def _compare(result, gold):
    for field_id, raw in gold.items():
        if field_id.startswith("_"):
            continue
        record = result.records[field_id]
        assert record.value == _expected(raw), f"{field_id}: got {record.value!r}, expected {raw!r}"
        assert record.citation is not None, field_id


def test_issue_information(documents):
    result = extract_issue_information(documents[DocType.NSE_ISSUE_INFO])
    assert result.problems == []
    _compare(result, GOLD["nse_issue_information"])
    assert result.snapshot is not None
    assert result.snapshot.retrieved_at.isoformat() == GOLD["nse_issue_information"]["_snapshot_retrieved_at"]


def test_security_parameters(documents):
    result = extract_security_parameters(documents[DocType.POST_ANCHOR_PARAMS])
    assert result.problems == []
    _compare(result, GOLD["nse_post_anchor_parameters"])


def test_anchor_letter(documents):
    extraction = extract_anchor_letter(documents[DocType.ANCHOR_LETTER])
    assert extraction.result.problems == []
    _compare(extraction.result, GOLD["anchor_allocation_letter"])
    main = next(t for t in extraction.tables if t.kind == "all")
    assert main.total_amount == Decimal(GOLD["anchor_allocation_letter"]["_total_amount_rupees"])
    assert sum(r.shares for r in main.rows) == main.total_shares


def test_every_citation_quote_is_on_its_page(documents):
    for doc_type, index in documents.items():
        if doc_type is DocType.ANCHOR_LETTER:
            records = extract_anchor_letter(index).result.records
        elif doc_type is DocType.NSE_ISSUE_INFO:
            records = extract_issue_information(index).records
        else:
            records = extract_security_parameters(index).records
        for record in records.values():
            if record.citation is not None:
                assert index.verify_citation(record.citation), f"{record.field_id} quote not on page {record.citation.pdf_page}"


@pytest.fixture(scope="module")
def rhp(private_settings, private_pack, tmp_path_factory):
    from ipo_note.extract.rhp import extract_rhp

    cache = private_settings.cache_root / "pages"
    registry = DocumentRegistry(tmp_path_factory.mktemp("reg-rhp") / "registry.json")
    registry.ingest_folder(private_pack, cache)
    record = registry.by_type(DocType.RHP)[0]
    pdf = extract_pdf_text(private_pack / record.relative_path, sha256=record.sha256, cache_dir=cache)
    index = TextIndex.build(record.doc_id, pdf)
    return extract_rhp(index), index


def test_rhp_values(rhp):
    extraction, _ = rhp
    gold = GOLD["rhp"]
    assert extraction.problems == []
    _compare(extraction, gold)
    for key, pdf_page in gold["_sections"].items():
        span = extraction.sections.spans[key]
        assert (span.start_pdf, span.method) == (pdf_page, "contents page, verified"), key
    assert (len(extraction.sellers), len(extraction.peers), len(extraction.directors)) == (gold["_sellers"], gold["_peers"], gold["_directors"])
    assert sum(s["shares"] for s in extraction.sellers) == Decimal(gold["rhp.ofs_shares"])


def test_rhp_citations_are_on_their_pages(rhp):
    extraction, index = rhp
    for key, record in extraction.records.items():
        if record.citation is not None:
            assert index.verify_citation(record.citation), f"{key} quote not on page {record.citation.pdf_page}"
