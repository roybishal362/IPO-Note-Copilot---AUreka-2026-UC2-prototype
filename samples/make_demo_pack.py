"""Build the synthetic demo pack: the public documents of a fictional IPO, as real PDF files.

    python samples/make_demo_pack.py            writes samples/packs/demo-optics/

Every name and figure is invented ("Demo Optics Limited" does not exist). The texts are the ones the tests check
(tests/fixtures_rhp.py and tests/fixtures_text.py), so what the demo shows and what the tests prove cannot drift
apart. This script only lays them out as PDF pages, adds the sections an offer document carries after its business
chapters (so the prospectus has the length the classifier expects of one), and writes an anchor allocation letter
whose book matches the exchange's anchor portion.

One issue, every document agreeing:

    offer 60,00,000 shares = fresh 20,00,000 + offer for sale 40,00,000; employees 20,000; price band Rs 390 to 410;
    bid lot 36; anchor portion 17,94,000 shares, allocated at Rs 410 (Rs 73,55,40,000) to ten investors;
    red herring prospectus dated October 20, 2026; anchor allocation October 30; bidding November 2 to 4.

The anchor book is built to show the anchor analytics: four domestic fund houses and insurers named in the letter's
own tables, one alternative investment fund, four investors that a legal form or a place shows to be foreign, and one
("SAMPLE GROWTH FUND") whose name proves nothing, which a reviewer must classify.

The fonts are the ones this machine has (Times New Roman for the prospectus, Arial for the exchange pages, both with
the rupee sign); elsewhere the PDF core fonts are used and the rupee sign is written "Rs.". The committed PDFs were
made on a machine with the fonts.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "tests"))

from fixtures_rhp import BOLD_LINES, demo_rhp_pages  # noqa: E402  (the synthetic texts the tests check)
from fixtures_text import NSE_ISSUE_PAGES, NSE_PARAMS_PAGES  # noqa: E402

OUT = HERE / "packs" / "demo-optics"
COMPANY = "Demo Optics Limited"
CIN = "U33100MH2012PLC123456"
PRICE = 410
FACE = 10

# (serial, name as the letter prints it, shares, the letter's own table: mutual_fund | insurance | other)
ANCHOR_BOOK: list[tuple[int, str, int, str]] = [
    (1, "DEMO MUTUAL FUND - DEMO FLEXI CAP FUND", 240_000, "mutual_fund"),
    (2, "DEMO MUTUAL FUND - DEMO SMALL CAP FUND", 180_000, "mutual_fund"),
    (3, "SAMPLE MUTUAL FUND - SAMPLE FOCUSED EQUITY FUND", 150_000, "mutual_fund"),
    (4, "EXAMPLE TRUSTEE LTD-A/C EXAMPLE MULTICAP FUND", 120_000, "mutual_fund"),
    (5, "EXAMPLE TRUSTEE LTD A/C EXAMPLE VALUE FUND", 60_000, "mutual_fund"),
    (6, "DEMO LIFE INSURANCE COMPANY LIMITED A/C - GROUP FUND ONE", 120_000, "insurance"),
    (7, "DEMO LIFE INSURANCE COMPANY LIMITED A/C - PENSION FUND", 60_000, "insurance"),
    (8, "ORIENT HARBOUR OPPORTUNITIES PTE LTD", 162_000, "other"),
    (9, "BLUE HERON EMERGING MARKETS FUND LLC", 144_000, "other"),
    (10, "EXAMPLE INDIA ALTERNATIVE INVESTMENT FUND - SERIES 2", 144_000, "other"),
    (11, "SAMPLE GROWTH FUND", 126_000, "other"),
    (12, "MAPLE CREST MAURITIUS FUND", 144_000, "other"),
    (13, "FICTIVE OFFSHORE FUND PCC", 144_000, "other"),
]
ANCHOR_TOTAL = 1_794_000
assert sum(s for _, _, s, _ in ANCHOR_BOOK) == ANCHOR_TOTAL, "the book must add up to the exchange's anchor portion"


# ----------------------------------------------------------------------------------------------- texts


def indian(n: int, places: int = 0) -> str:
    """12,34,567 grouping, as Indian documents print it."""
    whole, _, frac = f"{n:.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail]) + (f".{frac}" if places else "")


def _anchor_row(serial: int, name: str, shares: int, *, wrap: bool = False, split: bool = False) -> str:
    figures = f"{indian(shares)} {shares * 100 / ANCHOR_TOTAL:.2f}% {PRICE}.00 {indian(shares * PRICE, 2)}"
    if split:  # the serial number alone on its line, as some letters print it
        return f"{serial}.\n{name} {figures}"
    if wrap:  # a long name runs on to a second line
        cut = name.rindex(" ", 0, len(name) - 6)
        return f"{serial}. {name[:cut]}\n{name[cut + 1:]} {figures}"
    return f"{serial}. {name} {figures}"


def anchor_pages() -> list[str]:
    rows = [_anchor_row(s, n, sh, wrap=s == 6, split=s == 8) for s, n, sh, _ in ANCHOR_BOOK]
    first = (
        f"CIN: {CIN} www.demo-optics.example\n {COMPANY}\nDate: October 30, 2026\n"
        "Listing Department\nNational Stock Exchange of India Limited\nBSE Limited\n"
        f"Re: Initial public offering of equity shares of face value of ₹ {FACE} each of {COMPANY} (the “Offer”).\n"
        "Dear Sir/ Madam,\n"
        "The Board of Directors of our Company at their meeting held on October 30, 2026, in consultation with Demo "
        f"Capital\nLimited and Sample Securities Limited (the “BRLMs”), has finalized the allocation of {indian(ANCHOR_TOTAL)} "
        "Equity Shares in aggregate, to\nAnchor Investors at the Anchor Investor Allocation Price of "
        f"₹{PRICE}.00/- per Equity Share (including share premium of ₹ {PRICE - FACE}.00/- per Equity\nShare) in the "
        "following manner:\nS.\nNo.\nName of the Anchor Investor No. of Equity Shares allocated\n"
        + "\n".join(rows)
        + f"\nTOTAL {indian(ANCHOR_TOTAL)} 100.00% {indian(ANCHOR_TOTAL * PRICE, 2)}\n"
    )
    tail: list[str] = []
    for kind, sentence in (
        ("mutual_fund", "were allocated to {count} domestic Mutual Funds applied through a total of {schemes} schemes.\n"
                        "Set forth below is a scheme-wise detail of mutual funds:"),
        ("insurance", "were allocated to {count} Life Insurance Company (through {schemes} schemes)."),
    ):
        members = [(n, sh) for _, n, sh, k in ANCHOR_BOOK if k == kind]
        held = sum(sh for _, sh in members)
        houses = len({n.split(" - ")[0].split(" A/C")[0].split("-A/C")[0].split(" LTD")[0] for n, _ in members})
        tail.append(f"Out of the total allocation of {indian(ANCHOR_TOTAL)} Equity Shares to the Anchor Investors, "
                    f"{indian(held)} Equity Shares (i.e. {held * 100 / ANCHOR_TOTAL:.2f}% of\nthe total allocation to "
                    "Anchor Investors) " + sentence.format(count=houses, schemes=len(members)))
        tail.extend(f"{i}. {n} {indian(sh)} {sh * 100 / ANCHOR_TOTAL:.2f}% {PRICE}.00 {indian(sh * PRICE, 2)}"
                    for i, (n, sh) in enumerate(members, start=1))
        tail.append(f"TOTAL {indian(held)} {held * 100 / ANCHOR_TOTAL:.2f}% {indian(held * PRICE, 2)}")
    tail.append("The allocation is in accordance with the Red Herring Prospectus dated October 20, 2026 and the price "
                "band\nadvertisement dated October 27, 2026 and published on October 28, 2026.")
    tail.append("For Demo Optics Limited\nAuthorised Signatory\nCompany Secretary and Compliance Officer\n"
                "This letter is a synthetic document made for a software demonstration. Every name and figure is invented.")
    return [first, "\n".join(tail) + "\n"]


# The sections an offer document prints after its business chapters. They carry no figure a reader takes, so they add
# length without adding facts; the wording is generic and invented.
_ARTICLE_TITLES = (
    "Interpretation", "Share capital", "Increase of capital", "Reduction of capital", "Shares under the control of the "
    "Board", "Further issue of shares", "Share certificates", "Dematerialisation of securities", "Calls on shares",
    "Forfeiture of shares", "Lien", "Transfer of shares", "Transmission of shares", "Nomination", "Buy-back of shares",
    "Borrowing powers", "General meetings", "Notice of general meetings", "Quorum", "Chairperson of meetings",
    "Voting rights", "Proxies", "Postal ballot", "Board of Directors", "Appointment of additional directors",
    "Independent directors", "Retirement and rotation of directors", "Remuneration of directors", "Proceedings of the "
    "Board", "Committees of the Board", "Managing director and whole-time directors", "Key managerial personnel",
    "Company secretary", "The seal", "Dividends", "Interim dividends", "Unpaid or unclaimed dividends", "Capitalisation "
    "of profits", "Accounts", "Audit", "Inspection of records", "Service of documents", "Secrecy", "Winding up",
    "Indemnity", "Corporate social responsibility", "Related party transactions", "Investor grievances",
)
_ARTICLE_TEXT = (
    "The provisions of this Article apply subject to the Companies Act, 2013, the rules made under it and the "
    "regulations of the Securities and Exchange Board of India in force from time to time. Where a provision of law is "
    "amended, the Article is read with the amended provision. The Board may, by resolution, frame procedures to give "
    "effect to this Article, provided that no such procedure is inconsistent with the Memorandum of Association, these "
    "Articles or applicable law."
)


def _article_pages() -> list[str]:
    pages: list[str] = []
    lines = ["SECTION VIII - MAIN PROVISIONS OF ARTICLES OF ASSOCIATION",
             "MAIN PROVISIONS OF ARTICLES OF ASSOCIATION",
             "Pursuant to Schedule VI of the SEBI ICDR Regulations, the main provisions of the Articles of Association of "
             "our Company are detailed below.", ""]
    words = _ARTICLE_TEXT.split()
    for i, title in enumerate(_ARTICLE_TITLES, start=1):
        block = [f"Article {i}. {title}"]
        line = ""
        for w in words:
            if len(line) + len(w) + 1 > 112:
                block.append(line)
                line = w
            else:
                line = f"{line} {w}".strip()
        block.append(line)
        block.append("")
        if len(lines) + len(block) > 38:
            pages.append("\n".join(lines))
            lines = []
        lines.extend(block)
    pages.append("\n".join(lines))
    return pages


_OTHER_SECTIONS = [
    ("SECTION IX - OTHER INFORMATION\nMATERIAL CONTRACTS AND DOCUMENTS FOR INSPECTION",
     ["The copies of the following contracts which have been entered or are to be entered into by our Company, not being "
      "contracts entered into in the ordinary course of business, and the documents for inspection referred to below, "
      "may be inspected at our Registered Office between 10 a.m. and 5 p.m. on all working days from the date of this "
      "Red Herring Prospectus until the Bid/Offer Closing Date.",
      "Material contracts to the Offer: the offer agreement among our Company, the Selling Shareholders and the BRLMs; "
      "the registrar agreement; the cash escrow and sponsor bank agreement; the share escrow agreement; the syndicate "
      "agreement; and the underwriting agreement, to be entered into after the determination of the Offer Price.",
      "Material documents: the Memorandum and Articles of Association; the certificate of incorporation and the fresh "
      "certificate on conversion into a public company; the resolutions of our Board and our shareholders authorising "
      "the Offer; the consent letters of the Selling Shareholders; the examination report of our Statutory Auditors on "
      "the Restated Consolidated Financial Information; the industry report and the consent of its author; the "
      "in-principle approvals of the Stock Exchanges; and the due diligence certificate of the BRLMs."]),
    ("DECLARATION",
     ["We hereby declare that all relevant provisions of the Companies Act, 2013 and the guidelines, rules and "
      "regulations issued by the Government of India and the Securities and Exchange Board of India have been complied "
      "with, and that no statement made in this Red Herring Prospectus is contrary to them. We further certify that all "
      "statements in this Red Herring Prospectus are true and correct.",
      "Signed by the Directors of our Company: Meera Kalvani (Chairperson and Managing Director); Rohan Teskar "
      "(Whole-time Director and Chief Technology Officer); Nikhil Varadan (Non-Executive Director); Farah Quadri, "
      "Suresh Pallikal and Latha Moorthy (Independent Directors).",
      "Signed by the Chief Financial Officer and the Company Secretary and Compliance Officer of our Company.",
      "Place: Pune. Date: October 20, 2026.",
      "This red herring prospectus is a synthetic document made for a software demonstration. Every name, figure and "
      "statement in it is invented."]),
]


def _wrap(paragraph: str, width: int = 112) -> list[str]:
    out, line = [], ""
    for w in paragraph.split():
        if len(line) + len(w) + 1 > width:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    return [*out, line]


def rhp_pages() -> list[str]:
    """The test fixture's nineteen pages, then the closing sections; every page ends with its printed number."""
    pages = demo_rhp_pages(replace={
        "OFFER STRUCTURE .................................................. 14\n":
        "OFFER STRUCTURE .................................................. 14\n"
        "SECTION VIII - MAIN PROVISIONS OF ARTICLES OF ASSOCIATION ........ 17\n"
        "SECTION IX - OTHER INFORMATION\n"
        "MATERIAL CONTRACTS AND DOCUMENTS FOR INSPECTION .................. {material}\n"
        "DECLARATION ...................................................... {declaration}\n",
    })
    extra = _article_pages()
    closing = []
    for title, paragraphs in _OTHER_SECTIONS:
        body = [title, *[ln for p in paragraphs for ln in [*_wrap(p), ""]]]
        closing.append("\n".join(body))
    printed = 17
    numbered: list[str] = []
    for text in [*extra, *closing]:
        numbered.append(f"{printed}\n{text}")
        printed += 1
    material, declaration = printed - 2, printed - 1
    # the contents page names the closing sections at the pages they landed on
    pages = [p.replace("{material}", str(material)).replace("{declaration}", str(declaration)) for p in pages]
    # pad with the pages an offer document leaves blank, so the document has the length of one
    blanks = max(0, 52 - len(pages) - len(numbered))
    filler = [f"{printed + i}\nThis page has been intentionally left blank" for i in range(blanks)]
    return [*pages, *numbered, *filler]


# ----------------------------------------------------------------------------------------------- PDF


class Fonts:
    def __init__(self, regular: str, bold: str, rupee: bool) -> None:
        self.regular, self.bold, self.rupee = regular, bold, rupee


def register_fonts(family: str) -> Fonts:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    files = {"times": ("times.ttf", "timesbd.ttf"), "arial": ("arial.ttf", "arialbd.ttf")}[family]
    for folder in (Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/msttcorefonts"), Path("/Library/Fonts")):
        regular, bold = folder / files[0], folder / files[1]
        if regular.is_file() and bold.is_file():
            pdfmetrics.registerFont(TTFont(f"{family}-r", str(regular)))
            pdfmetrics.registerFont(TTFont(f"{family}-b", str(bold)))
            return Fonts(f"{family}-r", f"{family}-b", True)
    core = {"times": ("Times-Roman", "Times-Bold"), "arial": ("Helvetica", "Helvetica-Bold")}[family]
    return Fonts(core[0], core[1], False)


def write_pdf(path: Path, pages: list[str], *, fonts: Fonts, bold: frozenset[str] | set[str] = frozenset(),
              size: float = 9.0, number_at_foot: bool = False, title: str = "") -> Path:
    """One text line per PDF line, top to bottom; bold lines in the bold face. ``number_at_foot`` moves a page's
    first line (its printed number) to the foot of the page, where an offer document prints it."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    c.setTitle(title or path.stem)
    c.setAuthor("Synthetic demo pack (every name and figure invented)")
    c.setSubject("Synthetic document for a software demonstration")
    width, height = A4
    left, top, bottom = 42.0, height - 48.0, 52.0
    for text in pages:
        lines = text.rstrip("\n").split("\n")
        foot = None
        if number_at_foot and lines and lines[0].strip().isdigit():
            foot, lines = lines[0].strip(), lines[1:]
        leading = min(size * 1.32, (top - bottom) / max(1, len(lines)))
        font_size = min(size, leading / 1.2)
        y = top
        for line in lines:
            shown = line if fonts.rupee else line.replace("₹", "Rs.").replace("●", "*")
            is_bold = line in bold
            c.setFont(fonts.bold if is_bold else fonts.regular, font_size)
            c.drawString(left, y, shown)
            y -= leading
        if foot is not None:
            c.setFont(fonts.regular, 8.5)
            c.drawCentredString(width / 2, 30, foot)
        c.showPage()
    c.save()
    return path


def _headings(pages: list[str]) -> set[str]:
    """Bold lines for the whole prospectus: the fixture's narrative headings, every upper-case section title and the
    articles' titles."""
    found = set(BOLD_LINES)
    for page in pages:
        for line in page.split("\n"):
            s = line.strip()
            if not s or s.isdigit():
                continue
            letters = [ch for ch in s if ch.isalpha()]
            if letters and len(s) <= 90 and all(ch.isupper() for ch in letters) and "...." not in s:
                found.add(line)
            elif s.startswith("Article ") and len(s) < 70:
                found.add(line)
    return found


def build(out: Path = OUT) -> list[Path]:
    times, arial = register_fonts("times"), register_fonts("arial")
    rhp = rhp_pages()
    written = [
        write_pdf(out / "Demo Optics - Red Herring Prospectus.pdf", rhp, fonts=times, bold=_headings(rhp),
                  number_at_foot=True, title="Demo Optics Limited - Red Herring Prospectus (synthetic)"),
        write_pdf(out / "NSE - Issue Information - DEMOOPT.pdf", NSE_ISSUE_PAGES, fonts=arial, size=9.5,
                  title="Issue Information - NSE India (synthetic print)"),
        write_pdf(out / "NSE - Security Parameters - DEMOOPT.pdf", NSE_PARAMS_PAGES, fonts=arial, size=9.5,
                  title="Security Parameters - Demo Optics Limited (synthetic)"),
        write_pdf(out / "Anchor allocation letter 30.10.2026.pdf", anchor_pages(), fonts=times, size=9.5,
                  title="Demo Optics Limited - anchor allocation (synthetic)"),
    ]
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--out", type=Path, default=OUT, help="the pack folder to write (default: %(default)s)")
    args = parser.parse_args()
    for path in build(args.out):
        print(f"{path.relative_to(REPO) if path.is_relative_to(REPO) else path}  {path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
