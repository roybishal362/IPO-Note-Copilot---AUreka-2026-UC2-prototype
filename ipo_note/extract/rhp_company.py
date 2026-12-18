"""RHP facts about the issuer: identity, listing, incorporation, promoters, shareholding, selling shareholders,
board, litigation, regulatory declarations, anchor lock-in, objects and eligibility route.

Every fact is cross-checked where the document allows it: the CIN carries the incorporation year, the SEBI
shareholding pattern is re-added from its named holders, the selling shareholders must add up to the offer for
sale, and the board table must have as many directors as the text says.

Data minimisation: the board table also prints each director's home address, date of birth and DIN. Only the
name, designation and start of directorship are read, and citations stop before the address.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from ipo_note.extract.base import FieldFactory, TextIndex, parse_date
from ipo_note.extract.rhp_sections import (
    FLAGS,
    LONG_DATE,
    MONTH,
    SectionMap,
    bounds,
    name_key,
    search,
    search_sections,
    squash_spaces,
)
from ipo_note.parse.numbers import detect_unit, parse_number
from ipo_note.records import ExtractionMethod, FieldStatus

_CIN = r"\b([LU]\d{5}[A-Z]{2}(?:18|19|20)\d{2}[A-Z]{3}\d{6})\b"
_SMALL_WORDS = {"and", "of", "the", "for", "in", "on", "at", "by", "to"}
_ACRONYMS = {"LLP", "LLC", "LP", "HUF", "BSE", "NSE", "II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII"}
_WORD_NUMBERS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split())}


@dataclass
class CompanyFacts:
    sellers: list[dict[str, object]] = field(default_factory=list)
    directors: list[dict[str, object]] = field(default_factory=list)
    litigation: list[dict[str, object]] = field(default_factory=list)


def display_name(printed: str) -> str:
    """'TONBO IMAGING INDIA LIMITED' -> 'Tonbo Imaging India Limited'; mixed-case names are kept as printed.

    Each run of letters is capitalised ("(INDIA)" -> "(India)", "D’SOUZA" -> "D’Souza"), small words stay lower case
    inside a name, and acronyms such as LLP keep their capitals.
    """
    text = squash_spaces(printed)
    if text != text.upper():
        return text
    words = []
    for i, word in enumerate(text.split(" ")):
        if word.strip("().,&'’") in _ACRONYMS:
            words.append(word)
        elif i and word.lower() in _SMALL_WORDS:
            words.append(word.lower())
        else:
            words.append(re.sub(r"(?<![0-9a-z])[a-z]+", lambda m: m.group(0).capitalize(), word.lower()))
    return " ".join(words)


def _cover_end(index: TextIndex) -> int:
    return index.page_end(min(4, index.source.page_count))


def _whole(index: TextIndex) -> tuple[int, int]:
    return 0, len(index.text)


# --------------------------------------------------------------------------------------------- identity


def _identity(f: FieldFactory, index: TextIndex) -> str | None:
    cover = _cover_end(index)
    cin = search(index, r"(?:CORPORATE\s+IDENTITY\s+NUMBER|\bCIN)\s*[:\-]?\s*" + _CIN, 0, cover)
    if cin is not None:
        f.add("rhp.cin", "Corporate identity number", cin.group(1).upper(), cin, group=1,
              note="L = listed, U = unlisted; characters 9-12 give the year of incorporation")
    else:
        f.missing("rhp.cin", "Corporate identity number", "CIN not found on the cover pages")
    caps_name = re.compile(r"(?m)^[ \t]*([A-Z0-9][A-Z0-9&.,'’()\- ]{2,120}?\b(?:LIMITED|LTD\.?))[ \t]*$")
    names = list(caps_name.finditer(index.text, 0, cin.start() if cin is not None else cover))
    if names:
        match = names[-1]  # the issuer's name sits just above its CIN
        printed = match.group(1)
        f.add("rhp.company_name", "Issuer name", display_name(printed), match, group=1, note=f"printed as {squash_spaces(printed)!r}")
    else:
        f.missing("rhp.company_name", "Issuer name", "issuer name not found above the CIN on the cover page")
    return cin.group(1).upper() if cin is not None else None


def _promoters(f: FieldFactory, index: TextIndex, sections: SectionMap) -> list[str]:
    cover = search(index, r"OUR\s+PROMOTERS?\s*:\s*(.{3,400}?)\s*(?=\n\s*(?:DETAILS|THE\s+OFFER|TYPE|OFFER)\b|\n\s*\n)", 0, _cover_end(index))
    if cover is None:
        cover = search_sections(index, sections, r"Our\s+Promoters?\s+(?:are|is)\s+(.{3,400}?)\.\s", ("our_promoters",))
    if cover is None:
        f.missing("rhp.promoters", "Promoters", "promoter names not found on the cover page or in Our Promoters")
        return []
    text = squash_spaces(cover.group(1)).rstrip(".;, ")
    names = [display_name(n) for n in re.split(r",\s*|\s+AND\s+|\s+and\s+", text) if n.strip()]
    f.add("rhp.promoters", "Promoters", "; ".join(names), cover, group=1)
    return names


def _listing(f: FieldFactory, index: TextIndex) -> list[str]:
    listed = index.search(r"proposed\s+to\s+be\s+listed\s+on\s+(.{0,320}?)(?:\.\s|For\s+the\s+purpose)", flags=FLAGS)
    exchanges: list[str] = []
    if listed is not None:
        text = listed.group(1)
        sme = re.search(r"SME\s+Platform|Emerge", text, re.IGNORECASE) is not None
        if re.search(r"National\s+Stock\s+Exchange|\bNSE\b", text):
            exchanges.append("NSE Emerge" if sme and re.search(r"Emerge|NSE.{0,30}SME|SME.{0,30}NSE", text, re.I) else "NSE")
        if re.search(r"\bBSE\b|Bombay\s+Stock\s+Exchange", text):
            exchanges.append("BSE SME" if sme and re.search(r"BSE.{0,30}SME|SME.{0,30}BSE", text, re.I) else "BSE")
    if exchanges:
        f.add("rhp.listing_exchanges", "Proposed listing", ", ".join(sorted(exchanges)), listed, group=1)
    else:
        f.missing("rhp.listing_exchanges", "Proposed listing", "listing statement not found")
    approval = index.search(r"in-principle\s+approvals?\s+from\s+(.{2,60}?)\s+(?:for\s+(?:the\s+)?listing\s+of\s+the\s+Equity\s+Shares\s+)?"
                            r"pursuant\s+to\s+(?:their\s+)?letters?\s+(?:each\s+)?dated\s+" + LONG_DATE, flags=FLAGS)
    if approval is not None:
        f.add("rhp.in_principle_approval_date", "In-principle listing approval", parse_date(squash_spaces(approval.group(2))), approval,
              group=2, note=f"from {squash_spaces(approval.group(1))}")
    else:
        f.missing("rhp.in_principle_approval_date", "In-principle listing approval", "no in-principle approval statement found")
    designated = index.search(r"\b(NSE|BSE)\s+(?:is|will\s+be|shall\s+be)\s+the\s+Designated\s+Stock\s+Exchange", flags=FLAGS)
    if designated is not None:
        f.add("rhp.designated_exchange", "Designated stock exchange", designated.group(1).upper(), designated)
    return exchanges


def _incorporation(f: FieldFactory, index: TextIndex, sections: SectionMap, cin: str | None) -> None:
    pattern = (r"incorporated\s+as\s+(?:a\s+)?[“\"](.{3,150}?)[”\"].{0,260}?certificate\s+of\s+incorporation\s+dated\s+" + LONG_DATE)
    match = search_sections(index, sections, pattern, ("history", "general_information"))
    group = 2
    if match is None:
        match = search_sections(index, sections, r"(?:our\s+Company|the\s+Company)\s+was\s+incorporated\s+on\s+" + LONG_DATE,
                                ("history", "general_information", "capital_structure"))
        group = 1
    if match is None:
        f.missing("rhp.incorporation_date", "Date of incorporation", "incorporation statement not found")
        return
    day = parse_date(squash_spaces(match.group(group)))
    note = None
    if cin is not None and day is not None and int(cin[8:12]) != day.year:
        f.problems.append(f"rhp.incorporation_date: the CIN gives {cin[8:12]} but the document says {day.year}")
        note = f"conflicts with the CIN year {cin[8:12]}"
    elif cin is not None and day is not None:
        note = "matches the year in the CIN"
    f.add("rhp.incorporation_date", "Date of incorporation", day, match, group=group, note=note)
    if group == 2:
        f.add("rhp.original_name", "Name at incorporation", squash_spaces(match.group(1)), match, group=1)


# ----------------------------------------------------------------------------------------- shareholding


def _numbered_holders(text: str) -> list[tuple[str, Decimal, int, int]]:
    """'1. Ankit Kumar 3,036,700 5.30 ...' rows: (name, shares, start, end) with wrapped names joined."""
    row = re.compile(r"(?:^|\n)\s*\d{1,3}\.\s+((?:(?!\n\s*\d{1,3}\.\s)[^\d])+?)\s+(\d{1,3}(?:,\d{2,3})+|\d{1,9})\s+(\d{1,3}\.\d{1,2})\b")
    found = []
    for match in row.finditer(text):
        parsed = parse_number(match.group(2))
        if parsed.ok and parsed.value is not None:
            found.append((squash_spaces(match.group(1)).rstrip("*^#@$ "), parsed.value, match.start(1), match.end(3)))
    return found


@dataclass
class _Holding:
    group_shares: Decimal | None = None
    total_shares: Decimal | None = None
    promoters: list[str] = field(default_factory=list)
    promoter_group: list[str] = field(default_factory=list)


def _shareholding(f: FieldFactory, index: TextIndex, sections: SectionMap) -> _Holding:
    holding = _Holding()
    start, end = bounds(index, sections, "capital_structure")
    token = r"(?:-|–|—|Nil|\d[\d,]*)"
    category_a = search(index, r"\(A\)\s+Promoters?\s+(?:and|&)\s+Promoter\s+Group\s+(\d[\d,]*)\s+(\d[\d,]*)\s+" + token + r"\s+" + token
                        + r"\s+(\d[\d,]*)\s+(\d{1,3}\.\d{1,2})", start, end)
    total = None
    if category_a is not None:
        total = search(index, r"\bTotal\s+(\d[\d,]*)\s+(\d[\d,]*)\s+" + token + r"\s+" + token + r"\s+(\d[\d,]*)\s+100(?:\.0{1,2})?\b",
                       category_a.end(), min(end, category_a.end() + 3000))
    if category_a is None:
        f.missing("rhp.promoter_group_pre_shares", "Promoter and promoter group shares before the offer",
                  "SEBI shareholding pattern row (A) not found in the capital structure")
        f.missing("rhp.promoter_pre_issue_pct", "Promoter and promoter group holding before the offer", "shareholding pattern not found")
    else:
        shares = parse_number(category_a.group(3)).value
        printed_pct = parse_number(category_a.group(4)).value
        holding.group_shares = shares
        f.add("rhp.promoter_group_pre_shares", "Promoter and promoter group shares before the offer", shares, category_a, group=3,
              unit="shares", method=ExtractionMethod.TABLE)
        note = "as printed in the SEBI shareholding pattern (row A)"
        if total is not None:
            holding.total_shares = parse_number(total.group(3)).value
            if shares is not None and holding.total_shares:
                exact = shares * 100 / holding.total_shares
                computed = exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                note += f"; shares / total = {exact.quantize(Decimal('0.0001'))}%"
                if printed_pct is not None and abs(exact - printed_pct) >= Decimal("0.0101"):
                    f.problems.append(f"rhp.promoter_pre_issue_pct: printed {printed_pct}% but shares give {computed}%")
                elif printed_pct is not None and computed != printed_pct:
                    note += " (the document truncates rather than rounds)"
        f.add("rhp.promoter_pre_issue_pct", "Promoter and promoter group holding before the offer", printed_pct, category_a, group=4,
              unit="percent", method=ExtractionMethod.TABLE, note=note)
    # Named holders: "Promoters (A)" and "Promoter Group (B)" blocks of the shareholder-wise table.
    blocks = re.compile(r"Promoters?\s*\(A\)(.{0,2500}?)Promoter\s+Group\s*\(B\)(.{0,2500}?)(?=\(C\)|Public\s+Shareholders|Total\b)", re.DOTALL | re.IGNORECASE)
    named = blocks.search(index.text, start, end)
    if named is not None:
        promoters = _numbered_holders(named.group(1))
        group = _numbered_holders(named.group(2))
        holding.promoters = [name for name, *_ in promoters]
        holding.promoter_group = [name for name, *_ in group]
        named_total = sum((shares for _, shares, *_ in promoters + group), Decimal(0))
        if holding.group_shares is not None and named_total and named_total != holding.group_shares:
            f.problems.append(f"named promoter and promoter group holdings add up to {named_total:,}, row (A) says {holding.group_shares:,}")
    post = search(index, r"Post-Offer\s+Shareholding\s*(?:\(in\s*%\))?.{0,400}?Promoters?\s*\(A\).{0,200}?(\[\s*[●•]?\s*\])", start, end)
    if post is not None:
        f.add("rhp.promoter_post_issue_pct", "Promoter and promoter group holding after the offer", None, post, group=1, placeholder=True,
              unit="percent", note="printed [●]: fixed only in the prospectus; the calculation engine derives it from the shares sold")
    return holding


# ------------------------------------------------------------------------------------ selling shareholders


_TAIL = re.compile(
    rf"(?:\s*(?:bearing\s+)?(?:a\s+)?face\s+value\s+of\s+(?:₹|Rs\.?)\s*\d+(?:\.\d+)?\s+each)?"
    rf"(?:\s*(?:aggregating\s+(?:up\s+)?to\s+(?:₹|Rs\.?)\s*\S+\s+(?:million|crore|lakhs?)))?"
    rf"(?:\s*(?:{MONTH}\s+\d{{1,2}},\s*\d{{4}}|Not\s+applicable|N\.?A\.?))*",
    re.IGNORECASE,
)
_SELLER_TYPES = (
    ("promoter_group", r"Promoter\s+Group\s+Selling\s+Shareholders?"),
    ("promoter", r"Promoter\s+Selling\s+Shareholders?"),
    ("investor", r"(?:Investor|Other|Individual|Corporate)\s+Selling\s+Shareholders?"),
)


def _seller_rows(text: str, start: int, end: int) -> list[tuple[str, Decimal, int, int]]:
    rows: list[tuple[str, Decimal, int, int]] = []
    previous_end = start
    for match in re.finditer(r"Up\s+to\s+(\d[\d,]*)\s+Equity\s+Shares", text[start:end], re.IGNORECASE):
        m_start, m_end = start + match.start(), start + match.end()
        if rows and m_start - previous_end > 600:
            break  # the table has ended
        zone_start = previous_end
        if not rows:
            header = list(re.finditer(r"(?:resolution|letter|Offered\s+Shares|authori[sz]ation)\s*\n", text[previous_end:m_start], re.IGNORECASE))
            zone_start = previous_end + header[-1].end() if header else text.rfind("\n", previous_end, m_start) + 1 or previous_end
        zone = text[zone_start:m_start]
        name = squash_spaces(zone).strip(" ,;*#^@$")
        shares = parse_number(match.group(1)).value
        if name and shares is not None:
            rows.append((name, shares, zone_start + len(zone) - len(zone.lstrip()), m_end))
        tail = _TAIL.match(text, m_end)
        previous_end = tail.end() if tail else m_end
    return rows


def _sellers(f: FieldFactory, index: TextIndex, sections: SectionMap, promoters: list[str], holding: _Holding) -> list[dict[str, object]]:
    anchor = search_sections(index, sections, r"Approvals?\s+from\s+(?:the\s+)?Selling\s+Shareholders?|Selling\s+Shareholders?\s+Number\s+of\s+Offered\s+Shares",
                             ("regulatory_disclosures",))
    rows = _seller_rows(index.text, anchor.end(), min(len(index.text), anchor.end() + 8000)) if anchor else []
    source = "authority for the offer"
    if not rows:  # fall back to the cover-page table (it may list only the larger sellers)
        source = "cover page"
        cover = _cover_end(index)
        printed = [(squash_spaces(m.group(1)).strip(" ,;*#^"), parse_number(m.group(2)).value, m.start(1), m.end(2))
                   for m in re.finditer(r"([A-Z][^\n]{2,80}?)\s+(?:Promoter\s+Group|Promoter|Investor|Other|Individual|Corporate)\s+Selling\s+"
                                     r"Shareholders?\s+Up\s+to\s+(\d[\d,]*)", index.text[:cover])]
        rows = [(name, shares, start, end) for name, shares, start, end in printed if shares is not None]
    if not rows:
        f.missing("rhp.selling_shareholders", "Selling shareholders", "selling shareholder table not found")
        return []
    # Seller types from the cover table ("Promoter Selling Shareholder", ...) and from the promoter lists.
    cover_text = index.text[: _cover_end(index)]
    typed: dict[str, str] = {}
    for kind, pattern in _SELLER_TYPES:
        for match in re.finditer(pattern, cover_text, re.IGNORECASE):
            before = name_key(cover_text[max(0, match.start() - 160) : match.start()])
            for name, *_ in rows:
                if name_key(name) and before.endswith(name_key(name)) and name_key(name) not in typed:
                    typed[name_key(name)] = kind
    promoter_keys = {name_key(n) for n in promoters + holding.promoters}
    group_keys = {name_key(n) for n in holding.promoter_group}
    sellers: list[dict[str, object]] = []
    offered: list[tuple[str, Decimal]] = []  # (kind, shares offered)
    for name, shares, row_start, row_end in rows:
        key = name_key(name)
        kind = "promoter" if key in promoter_keys else "promoter_group" if key in group_keys else typed.get(key, "other")
        sellers.append({"name": name, "shares": shares, "type": kind})
        offered.append((kind, shares))
        f.add("rhp.selling_shareholders", "Shares offered by a selling shareholder", shares, None, unit="shares",
              citation=index.cite(row_start, row_end), row_label=name, column_header=kind, method=ExtractionMethod.TABLE,
              confidence=0.95, note=f"{kind.replace('_', ' ')}; from the {source}")
    total = sum((shares for _, shares in offered), Decimal(0))
    ofs = next((r.value for k, r in f.records.items() if k == "rhp.ofs_shares"), None)
    if isinstance(ofs, Decimal) and total != ofs:
        f.problems.append(f"selling shareholders add up to {total:,} shares; the offer for sale is {ofs:,} ({source})")
    promoter_ofs = sum((shares for kind, shares in offered if kind in ("promoter", "promoter_group")), Decimal(0))
    f.add("rhp.promoter_group_ofs_shares", "Shares offered by promoters and the promoter group", promoter_ofs, None, unit="shares",
          citation=index.cite(rows[0][2], rows[-1][3]), method=ExtractionMethod.TABLE, confidence=0.95,
          note="sum of the promoter and promoter-group rows of the selling shareholder table")
    return sellers


# -------------------------------------------------------------------------------------------------- board


def _board(f: FieldFactory, index: TextIndex, sections: SectionMap) -> list[dict[str, object]]:
    start, end = bounds(index, sections, "our_management")
    end = min(end, start + 60000)
    director = re.compile(r"(?:^|\n)\s*(\d{1,2})\.\s+([A-Z][^\n]{2,80}?)\s*\n\s*Designation\s*:\s*(.+?)\s*\n\s*(?=Address|Occupation|Date\s+of\s+birth|Term|DIN|Nationality)",
                          re.DOTALL)
    matches = list(director.finditer(index.text, start, end))
    directors: list[dict[str, object]] = []
    for i, match in enumerate(matches):
        block_end = matches[i + 1].start() if i + 1 < len(matches) else min(end, match.end() + 2500)
        since = re.search(r"Period\s+of\s+directorship\s*:\s*(?:Since|With\s+effect\s+from)\s+" + LONG_DATE, index.text[match.end() : block_end], FLAGS)
        name = squash_spaces(match.group(2)).rstrip("*#^ ")
        designation = squash_spaces(match.group(3)).rstrip("*#^@$† ")
        since_date = parse_date(squash_spaces(since.group(1))) if since else None
        entry: dict[str, object] = {"name": name, "designation": designation,
                                    "independent": "independent" in designation.lower(), "since": since_date}
        directors.append(entry)
        f.add("rhp.directors", "Director", designation, None, citation=index.cite(match.start(2), match.end(3)), row_label=name,
              column_header="designation", method=ExtractionMethod.TABLE, confidence=0.95,
              note=f"director since {since_date.isoformat()}" if since_date else None)
    size = search(index, r"Board\s+(?:has|comprises|consists\s+of)\s+(\w+)\s+Directors", start, end)
    if size is not None:
        count = _WORD_NUMBERS.get(size.group(1).lower()) or (int(size.group(1)) if size.group(1).isdigit() else None)
        if count is not None:
            f.add("rhp.board_size", "Number of directors", Decimal(count), size, group=1, unit="count")
            if directors and count != len(directors):
                f.problems.append(f"the text says {count} directors but the board table lists {len(directors)}")
    if not directors:
        f.missing("rhp.directors", "Board of directors", "board table not found in Our Management")
    return directors


# ---------------------------------------------------------------------------------------------- litigation


_LIT_COLUMNS = (
    ("criminal", r"Criminal\s+proceedings"),
    ("tax", r"Tax\s+proceedings"),
    ("regulatory", r"Statutory\s+or\s+regulatory\s+actions|Statutory/\s*regulatory|Actions?\s+by\s+statutory"),
    ("disciplinary", r"Disciplinary\s+actions"),
    ("material_civil", r"Material\s+civil|Other\s+pending\s+material"),
    ("amount", r"Aggregate\s+amount"),
)
_LIT_TOKEN = r"(?:Nil|N\.?\s?A\.?|-|–|\d[\d,]*(?:\.\d+)?)"
_LIT_NAMES = {"criminal": "criminal proceeding", "tax": "tax proceeding", "regulatory": "statutory or regulatory action",
              "disciplinary": "disciplinary action", "material_civil": "material civil litigation"}


def _litigation(f: FieldFactory, index: TextIndex) -> list[dict[str, object]]:
    head = index.search(r"Category\s+of\s+individuals\s*/?\s*entities(.{0,700}?Aggregate\s+amount\s+involved.{0,40}?\))", flags=FLAGS)
    if head is None:
        f.missing("rhp.litigation_summary", "Outstanding litigation summary", "summary litigation table not found")
        return []
    header = head.group(1)
    order = sorted((m.start(), key) for key, pattern in _LIT_COLUMNS for m in [re.search(pattern, header, re.IGNORECASE)] if m)
    columns = [key for _, key in order]
    if len(columns) < 4 or columns[-1] != "amount":
        f.problems.append(f"litigation table header not understood (columns {columns})")
        return []
    unit = detect_unit(header)
    multiplier = unit.unit.multiplier if unit else Decimal(1)
    cells = r"((?:[#*^$@]*\s*" + _LIT_TOKEN + r"\s*[#*^$@]*\s*){" + str(len(columns)) + "})"
    row_re = re.compile(r"\b(Against|By)\s+(?:our|the)\s+((?:(?!\b(?:Against|By)\s+(?:our|the)\b)[A-Za-z’'\s()/-])+?)\s+" + cells, re.IGNORECASE)
    rows: list[dict[str, object]] = []
    for match in row_re.finditer(index.text, head.end(), min(len(index.text), head.end() + 6000)):
        tokens = re.findall(_LIT_TOKEN, re.sub(r"[#*^$@]", " ", match.group(3)))
        if len(tokens) != len(columns):
            continue
        direction = match.group(1).capitalize()
        party = squash_spaces(match.group(2))
        label = f"{direction} our {party}"
        entry: dict[str, object] = {"direction": direction.lower(), "party": party}
        citation = index.cite(match.start(), match.end())
        for column, raw in zip(columns, tokens):
            text = raw.strip()
            if re.fullmatch(r"N\.?\s?A\.?", text, re.IGNORECASE):
                number, status, note = None, FieldStatus.NOT_APPLICABLE, "the document prints N.A."
            elif text.lower() in ("nil", "-", "–"):
                number, status, note = Decimal(0), FieldStatus.PENDING, f"the document prints {text!r} (none)"
            else:
                number, status, note = parse_number(text).value, FieldStatus.PENDING, None
            if column == "amount" and number is not None:
                number *= multiplier
                note = (note + "; " if note else "") + (f"printed {text} ({unit.unit.value})" if unit else f"printed {text}")
            entry[column] = number
            f.add(f"rhp.litigation.{column}", f"Litigation: {column.replace('_', ' ')}", number, None, citation=citation, row_label=label,
                  column_header=column, unit="rupee" if column == "amount" else "count", currency="INR" if column == "amount" else None,
                  method=ExtractionMethod.TABLE, confidence=0.95, status=status, note=note)
        rows.append(entry)
    if not rows:
        f.problems.append("litigation summary rows could not be read")
        return []
    parts = []
    for entry in rows:
        if entry["direction"] != "against":
            continue
        items = [f"{int(n)} {_LIT_NAMES[c]}{'s' if n != 1 else ''}" for c in _LIT_NAMES
                 for n in [entry.get(c)] if isinstance(n, Decimal) and n > 0]
        amount = entry.get("amount")
        if items:
            text = f"against the {str(entry['party']).lower()}: " + ", ".join(items)
            if isinstance(amount, Decimal) and amount > 0:
                crore = (amount / Decimal(10) ** 7).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                text += f" (₹{crore:,} crore involved, to the extent quantifiable)"
            parts.append(text)
    summary = "; ".join(parts) if parts else "no outstanding proceedings against the company, its promoters, directors or management"
    f.add("rhp.litigation_summary", "Outstanding litigation summary", summary[0].upper() + summary[1:], None,
          citation=index.cite(head.start(), head.end()), method=ExtractionMethod.TABLE, confidence=0.9,
          note="written by code from the summary litigation table; the reviewer reads the full section")
    return rows


# ------------------------------------------------------------------------------------------- declarations


_DECLARATIONS = (
    ("rhp.wilful_defaulter", "Declared a wilful defaulter or fraudulent borrower",
     r"none\s+of\s+(?:our\s+Company|the\s+Company|our\s+Promoters).{0,120}?(?:has|have)\s+been\s+(?:identified|declared|categori[sz]ed)\s+as\s+"
     r"(?:a\s+)?Wilful\s+Defaulters?"),
    ("rhp.debarred", "Debarred from the capital markets",
     r"(?:are|is)\s+not\s+(?:prohibited|debarred)\s+from\s+accessing\s+(?:or\s+operating\s+in\s+)?the\s+capital\s+markets?"),
    ("rhp.fugitive_offender", "Promoter or director declared a fugitive economic offender",
     r"none\s+of\s+our\s+Promoters\s+or\s+Directors\s+(?:has|have)\s+been\s+declared\s+(?:as\s+)?(?:a\s+)?Fugitive\s+Economic\s+Offenders?"),
)


def _declarations(f: FieldFactory, index: TextIndex, sections: SectionMap) -> None:
    for field_id, name, pattern in _DECLARATIONS:
        match = search_sections(index, sections, pattern, ("regulatory_disclosures",))
        if match is not None:
            f.add(field_id, name, False, match, note="negative declaration in the offer document")
        else:
            f.missing(field_id, name, "the offer document's declaration was not found; reviewer to confirm")


def _anchor_lock_in(f: FieldFactory, index: TextIndex) -> None:
    match = index.search(
        r"50\s*%\s+(?:of\s+)?(?:the\s+)?Equity\s+Shares\s+Allotted\s+to\s+(?:the\s+)?Anchor\s+Investors?.{0,120}?locked[\s-]*in\s+for\s+a\s+period\s+"
        r"(?:of\s+)?(\d+)\s+days.{0,200}?remaining\s+50\s*%.{0,160}?locked[\s-]*in\s+for\s+a\s+period\s+(?:of\s+)?(\d+)\s+days",
        flags=FLAGS,
    )
    if match is None:
        f.missing("rhp.anchor_lock_in", "Anchor lock-in terms", "anchor lock-in statement not found")
        return
    first, second = int(match.group(1)), int(match.group(2))
    f.add("rhp.anchor_lock_in", "Anchor lock-in terms", f"50% for {first} days and 50% for {second} days from allotment", match)


def _objects(f: FieldFactory, index: TextIndex, sections: SectionMap) -> None:
    sentence = search_sections(
        index, sections,
        r"The\s+objects?\s+of\s+the\s+(?:Offer|Issue|Fresh\s+Issue)\s+(?:is|are)\s+(.{20,700}?)(?<!\bRs)(?<!\bNo)(?<!\bLtd)\.(?=\s+[A-Z“\"]|\s*$)",
        ("objects_of_the_offer",),
    )
    if sentence is None:
        f.missing("rhp.objects", "Objects of the offer", "objects statement not found")
        return
    f.add("rhp.objects", "Objects of the offer", squash_spaces(sentence.group(1)).rstrip("."), sentence, group=1)


def _eligibility(f: FieldFactory, index: TextIndex) -> None:
    match = index.search(r"(?:pursuant\s+to|in\s+(?:accordance|compliance)\s+with|eligibility\s+criteria\s+(?:provided|specified)\s+in)\s+"
                         r"Regulation\s+(6\s*\(\s*[12]\s*\))", flags=FLAGS)
    if match is None:
        f.missing("rhp.eligibility_regulation", "ICDR eligibility route", "eligibility regulation not stated")
        return
    route = re.sub(r"\s+", "", match.group(1))
    note = ("profitability route: track record of net tangible assets, operating profit and net worth" if route == "6(1)"
            else "issuer does not meet 6(1); at least 75% of the net offer must go to QIBs")
    f.add("rhp.eligibility_regulation", "ICDR eligibility route", f"Regulation {route}", match, group=1, note=note)


# --------------------------------------------------------------------------------------------------- run


def extract_company_facts(f: FieldFactory, index: TextIndex, sections: SectionMap) -> CompanyFacts:
    cin = _identity(f, index)
    promoters = _promoters(f, index, sections)
    _listing(f, index)
    _incorporation(f, index, sections, cin)
    holding = _shareholding(f, index, sections)
    facts = CompanyFacts()
    facts.sellers = _sellers(f, index, sections, promoters, holding)
    facts.directors = _board(f, index, sections)
    facts.litigation = _litigation(f, index)
    _declarations(f, index, sections)
    _anchor_lock_in(f, index)
    _objects(f, index, sections)
    _eligibility(f, index)
    return facts
