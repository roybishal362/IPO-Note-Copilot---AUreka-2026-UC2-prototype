"""A synthetic bank reference (working, note and exposure deck) with known, seeded errors, for the reconciliation
tests. Every value is invented for the demo issuer of test_pipeline ("Demo Optics Limited"); the layout is a demo
template, described by profiles/demo/reference.yaml. Nothing here comes from a real bank document.

Seeded on purpose (item -> what the reconciliation must find):

    W.issue_size        120.00 crore, correct                              agrees
    W.ofs               =B3, the issue size instead of the OFS             link error
    W.size_check        =B4+B5, built on the wrong link                    follows from other differences (corrected 120)
    W.anchor            36.12 crore typed in, printed nowhere              unsupported input
    W.application       5,00,000 shares, not whole lots of 75              lot rounding
    W.free_float        33.33%, offered / pre-issue shares                 basis difference
    W.allotment_25x     0.40 crore against 0.399 crore                     immaterial
    W.anchor_actual     0 where the anchor letter gives 35.70 crore        unfilled input
    W.policy_profit     "Last 2 years" for a 3-year rule                   policy misquoted
    W.gmp               row now says "Listing gains"                       template changed
    template            a #REF! formula; a 80% label on an 85% formula; 2 days where the days cell says 3; the bank's
                        capital and reserves typed into a formula      broken, mislabelled (x2), typed constant
    N.issue             120.00 crore in the summary table                  agrees
    N.upper_band        125.00 crore in the text                           transcription error, and the note
                                                                           contradicts itself (120.00 / 125.00)
    N.peers RoNW        copied from EPS in two rows                        copied column
    N.directors         two designations swapped, a nominee called independent, one director left out
    D.cme_share         26.13% where 3,350 / 12,500 = 26.80%               internally inconsistent
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches

from ipo_note.reconcile.reference import ReferenceDeck, ReferenceNote, ReferenceSet, ReferenceWorkbook, SourcePages
from ipo_note.records import BuildClass, ExtractedFieldRecord, ExtractionMethod

D = Decimal
SHEET = "Summary sheet "  # with the trailing space templates often carry
COMPANY = "Demo Optics Limited"

PEERS = {  # name: (EPS, RoNW %) as the RHP prints them
    "Alpha Optics Limited": (D("10.50"), D("14.20")),
    "Beta Imaging Limited": (D("7.25"), D("9.80")),
    "Gamma Sensors Limited": (D("3.10"), D("11.40")),
}
DIRECTORS = {  # name: designation in the RHP
    "Ravi Menon": "Managing Director",
    "Asha Rao": "Independent Director",
    "Meera Iyer": "Whole-time Director",
    "Vikram Shah": "Nominee Director",
    "Kiran Das": "Independent Director",
}


def rec(field_id: str, value: object) -> ExtractedFieldRecord:
    return ExtractedFieldRecord(field_id=field_id, name=field_id, value=value, method=ExtractionMethod.TEXT,
                                evidence_confidence=0.95, build_class=BuildClass.PUBLIC)


def board_records() -> dict[str, ExtractedFieldRecord]:
    """The RHP's peer table and board, as the RHP parser would hand them over."""
    out = {}
    for name, (eps, ronw) in PEERS.items():
        out[f"rhp.peers.eps_diluted#{name}"] = rec(f"rhp.peers.eps_diluted#{name}", eps)
        out[f"rhp.peers.ronw#{name}"] = rec(f"rhp.peers.ronw#{name}", ronw)
    for name, role in DIRECTORS.items():
        out[f"rhp.directors#{name}"] = rec(f"rhp.directors#{name}", role)
    return out


def write_working(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    rows = [
        ("A1", "Synthetic IPO working (demo template)"),
        ("A3", "Issue size (Rs crore)"), ("B3", 120),
        ("A4", "Fresh issue (Rs crore)"), ("B4", 40),
        ("A5", "Offer for sale (Rs crore)"), ("B5", "=B3"),
        ("A6", "Fresh issue + offer for sale (Rs crore)"), ("B6", "=B4+B5"),
        ("A7", "Anchor portion (Rs crore)"), ("B7", 36.12),
        ("A8", "Application (shares)"), ("B8", 500000),
        ("A9", "Free float"), ("B9", 0.333333333333),
        ("A10", "Allotment at 25x (Rs crore)"), ("B10", 0.4),
        ("A11", "Days blocked"), ("B11", 3),
        ("A12", "Interest forgone (80% kept in deposit)"), ("B12", "=B3*85%*6.5%*2/365"),
        ("A13", "Pro rata allotment"), ("B13", "=#REF!*2"),
        ("A14", "Issue as a share of the bank's capital and reserves"), ("B14", "=B3/12850"),
        ("A15", "Profitability track record"), ("B15", "Last 2 years"),
        ("A16", "Listing gains"), ("B16", 5),
        ("A17", "Anchor allocation received (Rs crore)"), ("B17", 0),
    ]
    for ref, value in rows:
        ws[ref] = value
    wb.save(path)
    return path


def write_note(path: Path) -> Path:
    doc = Document()
    doc.add_paragraph("Synthetic investment note (demo)")
    doc.add_paragraph("Executive summary")
    table = doc.add_table(rows=2, cols=2)
    for r, (a, b) in enumerate([("Issuer", COMPANY),
                                ("Present issue", "Total issue size: Rs 120.00 Crs; lot of 75 shares")]):
        table.cell(r, 0).text, table.cell(r, 1).text = a, b
    doc.add_paragraph("At the upper band the issue size is Rs 125.00 crore.")
    doc.add_paragraph("Peer comparison")
    peers = [("Company", "EPS (Rs)", "RoNW (%)"),
             ("Alpha Optics Limited", "10.50", "10.50"),  # RoNW copied from EPS
             ("Beta Imaging Limited", "7.25", "7.25"),  # RoNW copied from EPS
             ("Gamma Sensors Limited", "3.10", "11.40")]
    table = doc.add_table(rows=len(peers), cols=3)
    for r, row in enumerate(peers):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    doc.add_paragraph("Board of directors")
    board = [("Name", "Designation"), ("Ravi Menon", "Managing Director"),
             ("Asha Rao", "Whole-time Director"),  # swapped with Meera Iyer
             ("Meera Iyer", "Independent Director"),
             ("Vikram Shah", "Independent Director")]  # a nominee; Kiran Das is left out
    table = doc.add_table(rows=len(board), cols=2)
    for r, (a, b) in enumerate(board):
        table.cell(r, 0).text, table.cell(r, 1).text = a, b
    doc.save(path)
    return path


def write_deck(path: Path) -> Path:
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Capital market exposure"
    box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(8), Inches(2)).text_frame
    box.text = "Exposure as on September 30, 2026: Rs 3,350.00 Crore"
    box.add_paragraph().text = "26.13% of net worth"
    deck.save(path)
    return path


def sources() -> tuple[SourcePages, ...]:
    return (
        SourcePages("RHP-1", "the RHP", (
            "The offer comprises a fresh issue of 2,000,000 equity shares aggregating Rs 40.00 crore and an offer "
            "for sale of 4,000,000 equity shares.",
            "Price band: Rs 190 to Rs 200 per equity share. Bids for a minimum of 75 equity shares.")),
        SourcePages("ANCHOR-1", "the anchor letter", (
            "1,785,000 equity shares allocated to anchor investors at Rs 200 per equity share.",)),
    )


def reference_set(folder: Path) -> ReferenceSet:
    return ReferenceSet(
        working=ReferenceWorkbook.read("REFWORK-1", write_working(folder / "working.xlsx")),
        note=ReferenceNote.read("REFNOTE-1", write_note(folder / "note.docx")),
        deck=ReferenceDeck.read("EXPOSURE-1", write_deck(folder / "deck.pptx")),
        sources=sources())
