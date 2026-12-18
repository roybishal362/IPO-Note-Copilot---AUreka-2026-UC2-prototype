"""A synthetic anchor book for a fictional issuer: twelve allocation lines, nine investors, ₹200 a share.

One list of lines feeds the letter's text, the calculation inputs and the pipeline's documents, so the three cannot
drift apart. Every figure can be checked by hand (1,000,000 shares, so each 10,000 shares is 1%):

    ALPHA   two schemes of a fund house          2,50,000   25%   mutual funds (the letter's table)
    BETA    two schemes through a trustee        1,50,000   15%   mutual funds ("LTD-A/C" printed two ways)
    DELTA   a Singapore company (PTE)            1,20,000   12%   foreign, by its legal form
    GAMMA   two accounts of one insurer          1,00,000   10%   life insurers (the letter's table)
    IOTA    a limited liability company (LLC)    1,00,000   10%   foreign, by its legal form
    EPSILON an alternative investment fund          90,000    9%   domestic, by its name
    ETA     nothing in the name says                80,000    8%   NOT CLASSIFIED
    ZETA    a name on the foreign list              60,000    6%   foreign, by name
    OMEGA   a name on the Indian list               50,000    5%   domestic, by name

The name rules are injected (RULES), so these tests do not depend on the packaged lists in anchor_origin.yaml.
"""

from __future__ import annotations

from decimal import Decimal

from calc_fixtures import D, demo_inputs, q

from ipo_note.calc.inputs import AnchorLine, CalcInputs
from ipo_note.config.models import AnchorRules

PRICE = 200
TOTAL = 1_000_000

RULES = AnchorRules(
    foreign_forms=("PTE", "LLC", "PCC"),
    foreign_places=("SINGAPORE", "HONG KONG"),
    foreign_institutions=("ACME GLOBAL",),
    aif_phrases=("ALTERNATIVE INVESTMENT FUND", "AIF"),
    domestic_institutions=("STATE BANK",),
)

# (serial, name as the letter prints it, shares, the letter's own table: mutual_fund | insurance | other)
BOOK: list[tuple[int, str, int, str]] = [
    (1, "ALPHA MUTUAL FUND - ALPHA FLEXI CAP FUND", 150_000, "mutual_fund"),
    (2, "ALPHA MUTUAL FUND - ALPHA SMALL CAP FUND", 100_000, "mutual_fund"),
    (3, "BETA TRUSTEE LTD-A/C BETA MULTICAP FUND", 80_000, "mutual_fund"),
    (4, "BETA TRUSTEE LTD A/C BETA VALUE FUND", 70_000, "mutual_fund"),
    (5, "GAMMA LIFE INSURANCE COMPANY LIMITED A/C - GROUP FUND ONE", 60_000, "insurance"),
    (6, "GAMMA LIFE INSURANCE COMPANY LIMITED A/C - PENSION FUND", 40_000, "insurance"),
    (7, "DELTA ASIA OPPORTUNITIES PTE LTD", 120_000, "other"),
    (8, "EPSILON INDIA ALTERNATIVE INVESTMENT FUND - SERIES 2", 90_000, "other"),
    (9, "ZETA ACME GLOBAL FUNDS", 60_000, "other"),
    (10, "ETA GROWTH FUND", 80_000, "other"),
    (11, "IOTA VENTURES LLC", 100_000, "other"),
    (12, "OMEGA STATE BANK PENSION FUND", 50_000, "other"),
]
# What the letter says about its two sub-tables (the figures the grouping is checked against).
STATED = {"mf_shares": 400_000, "mf_pct": "40.00", "mf_count": 2, "mf_schemes": 4,
          "insurance_shares": 100_000, "insurance_pct": "10.00", "insurance_count": 1, "insurance_schemes": 2}


def _indian(n: int, places: int = 0) -> str:
    whole, _, frac = f"{n:.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail]) + (f".{frac}" if places else "")


def _row(serial: int, name: str, shares: int, *, wrap: bool = False, split: bool = False) -> str:
    numbers = f"{_indian(shares)} {shares * 100 / TOTAL:.2f}% {PRICE}.00 {_indian(shares * PRICE, 2)}"
    if split:  # the serial number alone on its line, then the name and the figures
        return f"{serial}.\n{name} {numbers}"
    if wrap:  # the name runs on to a second line, which ends with the figures
        cut = name.rindex(" ", 0, len(name) - 6)
        return f"{serial}. {name[:cut]}\n{name[cut + 1:]} {numbers}"
    return f"{serial}. {name} {numbers}"


def letter_pages(book: list[tuple[int, str, int, str]] = BOOK) -> list[str]:
    """The allocation letter as text: the table of every line, then the mutual-fund and the insurer tables."""
    total = sum(shares for _, _, shares, _ in book)
    rows = [_row(s, n, sh, wrap=s == 5, split=s == 7) for s, n, sh, _ in book]
    first = (f"CIN: U00000MH2001PLC000000 www.example.com\n Demo Optics Limited\nDate: November 3, 2026\n"
             "Listing Department\nNational Stock Exchange of India Limited\n"
             "Re: Initial public offering of equity shares of face value of ₹ 10 each of Demo Optics Limited (the “Offer”).\n"
             "Dear Sir/ Madam,\n"
             "The Board of Directors of our Company at their meeting held on November 3, 2026, in consultation with Demo "
             f"Capital\nLimited (the “BRLM”), has finalized the allocation of {_indian(total)} Equity Shares in aggregate, to "
             f"Anchor Investors at the\nAnchor Investor Allocation Price of ₹{PRICE}.00/- per Equity Share (including share "
             f"premium of ₹ {PRICE - 10}.00/- per Equity\nShare) in the following manner:\nS.\nNo.\nName of the Anchor "
             "Investor No. of Equity Shares allocated\n" + "\n".join(rows) + "\n"
             f"TOTAL {_indian(total)} 100.00% {_indian(total * PRICE, 2)}\n")
    pages = [first]
    tail = []
    for kind, label, sentence in (
            ("mutual_fund", "mutual_funds", "were allocated to {count} domestic Mutual Funds applied through a total of "
                                            "{schemes} schemes.\nSet forth below is a scheme-wise detail of mutual funds:"),
            ("insurance", "insurance", "were allocated to {count} Life Insurance Company (through {schemes} schemes).")):
        members = [(n, sh) for _, n, sh, k in book if k == kind]
        if not members:
            continue
        held = sum(sh for _, sh in members)
        houses = len({n.split()[0] for n, _ in members})
        tail.append(f"Out of the total allocation of {_indian(total)} Equity Shares to the Anchor Investors, "
                    f"{_indian(held)} Equity Shares (i.e. {held * 100 / total:.2f}% of\nthe total allocation to Anchor "
                    "Investors) " + sentence.format(count=houses, schemes=len(members)))
        tail.extend(f"{i}. {n} {_indian(sh)} {sh * 100 / total:.2f}% {PRICE}.00 {_indian(sh * PRICE, 2)}"
                    for i, (n, sh) in enumerate(members, start=1))
        tail.append(f"TOTAL {_indian(held)} {held * 100 / total:.2f}% {_indian(held * PRICE, 2)}")
    tail.append("The allocation is in accordance with the Red Herring Prospectus dated October 28, 2026 and the price band\n"
                "advertisement dated October 28, 2026 and published on October 29, 2026.")
    pages.append("\n".join(tail) + "\n")
    return pages


def line(serial: int, name: str, shares: int | None, category: str = "other", *, amount: int | None = -1) -> AnchorLine:
    """An allocation line as the calculation reads it. ``amount`` defaults to shares × the price; None leaves it unread."""
    printed = shares * PRICE if amount == -1 and shares is not None else amount
    return AnchorLine(
        serial=serial, name=name, letter_category=category,
        shares=q(shares, f"shares line {serial}", "shares", ref=f"anchor.allocation_rows.shares#{serial}. {name}"),
        printed_amount=q(printed, f"amount line {serial}", "rupee", ref=f"anchor.allocation_rows.amount#{serial}. {name}"))


def lines(book: list[tuple[int, str, int, str]] = BOOK) -> tuple[AnchorLine, ...]:
    return tuple(line(serial, name, shares, kind) for serial, name, shares, kind in book)


def stated(**overrides: int | str | None) -> dict[str, object]:
    figures = {**STATED, **overrides}
    units = {"shares": "shares", "pct": "percent", "count": "count", "schemes": "count"}
    return {key: q(value, f"stated {key}", units[key.rsplit("_", 1)[1]], ref=f"anchor.{key}")
            for key, value in figures.items() if value is not None}


def anchor_inputs(book: list[tuple[int, str, int, str]] = BOOK, **overrides: object) -> CalcInputs:
    total = sum(shares for _, _, shares, _ in book)
    base: dict[str, object] = dict(anchor_lines=lines(book), anchor_stated=stated(),
                                   anchor_shares=q(total, "anchor shares", "shares"),
                                   anchor_price=q(PRICE, "anchor price", "rupee_per_share"))
    base.update(overrides)
    return demo_inputs(**base)


__all__ = ["BOOK", "D", "Decimal", "PRICE", "RULES", "STATED", "TOTAL", "anchor_inputs", "letter_pages", "line", "lines",
           "stated"]
