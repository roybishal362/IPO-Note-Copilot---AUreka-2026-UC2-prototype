"""The investment-committee note, as a Word document (and a PDF exported from it by Word).

Every line carries a label that says where it comes from, so a reader never has to guess what a machine wrote:

  F   a fact read from a document (the source and page are in the annex)
  C   a calculation by the engine (the formula and inputs are in the Working workbook)
  R   an entry a reviewer made
  AI  checked text from public facts, identified separately from the issuer's own words

The sections follow the bank's own note: the issuer and its board, the business in the offer document's words, the
issue, the financials and valuation, the anchor book, the key risks, the proposal, the policy tests and the findings,
then the points for the committee and the sign-off. Two sections the bank's layout lacks (industry outlook, key risks)
are marked as added. The note states what is missing and what is undecided instead of covering it: a section whose
facts were not found says so in place, and the status banner at the top repeats the policy outcome and the open
findings. The sign-off block carries the audit trail's head when the version was written, so a reader can check later
that the trail still holds it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from docx.document import Document as DocxDocument

from ipo_note.calc.anchor import CATEGORY_LABEL, ORIGIN_LABEL, ORIGINS, AnchorBook
from ipo_note.extract.rhp_narrative import clip
from ipo_note.calc.inputs import PeriodLabel
from ipo_note.pipeline import RunResult
from ipo_note.records import ComplianceStatus, ExceptionRecord
from ipo_note.render.word import GREY, SEVERITY_FILL, WordDoc, export_pdf
from ipo_note.verify.facts import FactStatus, concept_of

STATUS_FILL = {  # policy test status -> cell shading
    ComplianceStatus.COMPLIANT: "DFF0D8", ComplianceStatus.CONDITIONAL: "FFF2CC",
    ComplianceStatus.BREACHED: "F4CCCC", ComplianceStatus.MANUAL_REVIEW: "FCE5CD",
}

TO = "Investment Committee"
FROM = "Treasury Front Office"
CR = Decimal(10) ** 7
TAGS = {"F": "Fact read from a document", "C": "Calculated by the engine", "R": "Entered by a reviewer",
        "AI": "Drafted by a language model"}
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
ADDED = "added to the bank's note layout"


# ------------------------------------------------------------------------------------------- formatting


def indian(x: Decimal, places: int = 2) -> str:
    """12,34,56,789.50: the grouping the bank's documents use."""
    q = x.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) if places else x.quantize(Decimal(1), ROUND_HALF_UP)
    sign = "-" if q < 0 else ""
    whole, _, frac = f"{abs(q):f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    text = ",".join([*groups, tail])
    return f"{sign}{text}{'.' + frac if places else ''}"


def _day(d: date) -> str:
    return f"{d.day} {d.strftime('%B %Y')}"


def rupees(x: Decimal | None) -> str:
    return "not available" if x is None else f"Rs {indian(x)}"


def crore(x: Decimal | None, places: int = 2) -> str:
    return "not available" if x is None else f"Rs {indian(x / CR, places)} crore"


def in_crore(x: Decimal | None, places: int = 2) -> str:
    """A table cell under a "Rs crore" header: the figure alone."""
    return "-" if x is None else indian(x / CR, places)


def number(x: Decimal | None, places: int = 0) -> str:
    return "not available" if x is None else indian(x, places)


def times(x: Decimal | None) -> str:
    return "not available" if x is None else f"{indian(x, 2)}x"


def percent(x: Decimal | None, places: int = 2) -> str:
    return "not available" if x is None else f"{indian(x, places)}%"


_RUPEE = re.compile(r"\u20b9\s?(?=[-\u2212]?\d)")


def house(text: str) -> str:
    """Engine text in the note's house style: an amount reads "Rs 1,500.00 crore", as in the bank's own notes, so one
    note never mixes "Rs" and the rupee sign. Never applied to a quotation or to a reviewer's own words, which keep
    their exact text."""
    return _RUPEE.sub("Rs ", text)


# --------------------------------------------------------------------------------------------- document


@dataclass(frozen=True)
class AuditStamp:
    """The audit trail when a version was written: how many entries, the hash of the last, and whether it checked out.
    The note prints it; `ipo-note audit verify --expect COUNT:HASH` shows later that the trail still holds that entry."""

    entries: int
    head: str | None
    intact: bool
    problem: str | None = None


@dataclass
class _Source:
    """One cited fact, kept for the annex."""

    number: int
    key: str
    where: str


class _Note(WordDoc):
    def __init__(self, result: RunResult, trail: AuditStamp | None = None):
        super().__init__(header="DRAFT for committee consideration · not approved until the maker-checker sign-off "
                                "is complete", footer=f"Run {result.fingerprint[:12]}")
        self.r = result
        self.trail = trail
        self.sources: list[_Source] = []
        self._source_numbers: dict[str, int] = {}
        self._sections = 0

    def section(self, title: str, *, upper: bool = True) -> None:
        """A numbered section heading; a section left out (no anchor book) leaves no gap in the numbers."""
        self._sections += 1
        self.heading(f"{self._sections}. {title}", upper=upper)

    # ----------------------------------------------------------------------------------------- facts

    def cite(self, fact_key: str) -> str:
        """A short marker for a fact's source; the annex lists the document and page."""
        fact = self.r.facts.get(concept_of(fact_key))
        if fact is None or fact.chosen is None:
            return ""
        cand = fact.chosen
        if cand.ref in self._source_numbers:
            return f" [{self._source_numbers[cand.ref]}]"
        number_ = len(self.sources) + 1
        cite = cand.record.citation
        where = cand.doc_id
        if cite is not None:
            if cite.printed_page:
                where += f", page {cite.printed_page}"
            elif cite.pdf_page:
                where += f", PDF page {cite.pdf_page}"
            elif cite.locator:
                where += f", {cite.locator}"
        self.sources.append(_Source(number_, cand.key, where))
        self._source_numbers[cand.ref] = number_
        return f" [{number_}]"

    def when(self, key: str) -> str | None:
        """A date fact in the bank's style (15 October 2026); anything that is not an ISO date is shown as printed."""
        raw = self.text(key)
        if raw is None:
            return None
        try:
            return _day(date.fromisoformat(raw))
        except ValueError:
            return raw

    def text(self, key: str) -> str | None:
        fact = self.r.facts.get(concept_of(key))
        if fact is None or not fact.usable or fact.value is None:
            return None
        return str(fact.value)

    def not_applicable(self, key: str) -> bool:
        """The document prints the item as nil / not applicable (a fresh issue of NIL shares, for example)."""
        fact = self.r.facts.get(concept_of(key))
        return fact is not None and fact.status is FactStatus.NOT_APPLICABLE

    def shares(self, key: str) -> str:
        v = self.num(key)
        if v is not None:
            return "Nil" if v == 0 else f"{number(v)} equity shares"
        return "Nil (printed as not applicable in the offer document)" if self.not_applicable(key) else ""

    def num(self, key: str) -> Decimal | None:
        fact = self.r.facts.get(concept_of(key))
        if fact is None or not fact.usable or not isinstance(fact.value, Decimal):
            return None
        return fact.value

    def metric(self, metric_id: str) -> Decimal | None:
        return self.r.calc.value(metric_id)

    def line(self, label: str, tag: str, value: str, *, cite_key: str | None = None) -> list[str]:
        suffix = self.cite(cite_key) if cite_key else ""
        return [label, tag, (value or "not available") + suffix]

    def listed(self, field_id: str) -> list[tuple[str, str]]:
        """(fact key, text) of a list the offer document gives in its own order: the paragraphs of its business
        overview, its strengths and strategies, its numbered risk factors."""
        def order(item: tuple[str, object]) -> tuple[int, int, str]:
            row = item[0]
            return (0, int(row), row) if row.isdigit() else (1, 0, row)

        return [(f"{field_id}#{row}", fact.value.strip()) for row, fact in sorted(self.r.facts.by_row(field_id).items(),
                                                                                 key=order)
                if fact.usable and isinstance(fact.value, str) and fact.value.strip()]

    def record_note(self, key: str) -> str | None:
        """What the reader noted beside a fact (an industry report "commissioned and paid for by the issuer")."""
        fact = self.r.facts.get(concept_of(key))
        return fact.chosen.record.note if fact is not None and fact.chosen is not None else None


# ------------------------------------------------------------------------------------------- sections


# The status box takes the colour of the policy outcome, not of the findings: a breach reads red even when nothing
# blocks the note itself.
_OUTCOME_FILL = {"eligible": "DFF0D8", "eligible_subject_to_conditions": "FFF2CC", "manual_review_required": "FCE5CD",
                 "not_eligible_as_proposed": "F4CCCC", "blocked": "F4CCCC"}


def _findings_line(r: RunResult) -> str:
    """The findings in one line, as they stand in a note: the note is written only after the G1 review is complete,
    so an open finding there is one the reviewer chose to leave open, not one still waiting for a reviewer."""
    e = r.exception_summary
    if e.blocking or not e.open:
        return e.headline
    return f"{e.open} finding(s) left open at review, each listed under Open findings; none blocks approval"


def _banner(n: _Note) -> None:
    c, e = n.r.compliance.summary, n.r.exception_summary
    findings = "F4CCCC" if e.blocking else "FFF2CC" if e.open else "DFF0D8"
    n.table(None, [17.4], [[house(f"Status: {c.headline}")], [house(f"Findings: {_findings_line(n.r)}")]],
            fills={(0, 0): _OUTCOME_FILL.get(c.outcome, "FCE5CD"), (1, 0): findings})
    for line in (c.strictest_condition, c.ceiling):
        if line:
            n.para(house(line[:1].upper() + line[1:]), italic=True, size=8.5)


def _header(n: _Note) -> None:
    x = n.r.inputs
    company = x.company or "the issuer"
    n.title("Investment Committee Note")
    n.table(None, [3.0, 14.4], [
        ["Date", _day(n.r.as_of) if isinstance(n.r.as_of, date) else str(n.r.as_of)],
        ["To", TO], ["From", FROM],
        ["Subject", f"Approval for investment in the initial public offer of {company}"],
    ], bold_first=True)
    n.para(f"Tested as at {n.r.as_of} ({n.r.as_of_basis}). Board: {n.r.board}.", size=8.5, color=GREY)


def _summary(n: _Note) -> None:
    r, x = n.r, n.r.inputs
    n.section("Executive summary")
    rows: list[list[str]] = []
    rows.append(n.line("Issuer", "F", f"{x.company or 'not available'}"
                       + (f" (CIN {n.text('rhp.cin')})" if n.text("rhp.cin") else ""), cite_key="rhp.company_name"))
    rows.append(n.line("Symbol / board", "F", f"{n.text('issue.symbol') or 'not available'} · {r.board}",
                       cite_key="issue.symbol"))
    rows.append(n.line("Industry", "R", r.request.reviewer.issuer_industry or "not entered"))
    business = n.listed("rhp.business_overview")
    if business:
        key, text = business[0]
        rows.append(n.line("Business", "F", _quoted(clip(text, 360)), cite_key=key))
    else:
        rows.append(["Business", "F", "Not found in the offer document's business section: the reviewer should read "
                     "'Our Business' in the RHP."])
    if r.narrative is not None:
        rows.append(["In brief", "AI", f"{r.narrative.text} (Drafted by {r.narrative.model_id} from public facts "
                     f"only; all {r.narrative.figures_checked} figures in it match those facts. A reviewer reads it "
                     "against the cited facts in this note.)"])
    rows.append(n.line("Promoters", "F", n.text("rhp.promoters") or "", cite_key="rhp.promoters"))
    rows.append(n.line("Incorporated", "F", n.when("rhp.incorporation_date") or "", cite_key="rhp.incorporation_date"))
    rows.append(n.line("Fresh issue", "F", n.shares("issue.fresh_issue_shares"), cite_key="issue.fresh_issue_shares"))
    rows.append(n.line("Offer for sale", "F", n.shares("issue.ofs_shares"), cite_key="issue.ofs_shares"))
    face = n.num("issue.face_value")
    rows.append(n.line("Face value", "F", rupees(face) if face is not None else "", cite_key="issue.face_value"))
    low, high = n.num("issue.price_band_low"), n.num("issue.price_band_high")
    rows.append(n.line("Price band", "F", f"{rupees(low)} to {rupees(high)} per share" if low and high else "",
                       cite_key="issue.price_band_high"))
    lot = n.num("issue.lot_size")
    rows.append(n.line("Bid lot", "F", f"{number(lot)} shares" if lot is not None else "", cite_key="issue.lot_size"))
    rows.append(["Issue size", "C", f"{crore(n.metric('issue.size@cap'))} at the cap; "
                 f"{crore(n.metric('issue.size@floor#standard'))} at the floor"])
    rows.append(["Post-issue market capitalisation", "C", f"{crore(n.metric('valuation.market_cap@cap'))} at the cap"])
    rows.append(n.line("Bidding opens / closes", "F", f"{n.when('issue.open_date') or 'not available'} to "
                       f"{n.when('issue.close_date') or 'not available'}", cite_key="issue.open_date"))
    rows.append(n.line("Book running lead managers", "F", n.text("issue.brlms") or "", cite_key="issue.brlms"))
    rows.append(n.line("Listing", "F", n.text("rhp.listing_exchanges") or "", cite_key="rhp.listing_exchanges"))
    objects = n.text("rhp.objects")
    if objects:  # the issuer's own words, so quoted as written (first letter and rupee sign included)
        cut = len(objects) > 700
        objects = _quoted(objects[:700].rsplit(" ", 1)[0] + " …" if cut else objects) + (
            " (the rest in the offer document)" if cut else "")
    rows.append(n.line("Objects of the offer", "F", objects or "", cite_key="rhp.objects"))
    if r.ai_checks:
        for item in r.ai_checks.readings("proposed"):
            ai = item.ai
            rows.append([item.label, "AI", f"AI-proposed, not used in calculations: {ai.value} "
                         f"({ai.doc_id}, PDF p. {ai.page})"])
    n.table(["Item", "Label", "Detail"], [4.2, 1.3, 11.9], rows, bold_first=True)


def _quoted(text: str) -> str:
    return f"“{text}”"


_BOARD_ORDER = (("chair", 0), ("managing", 1), ("whole-time", 2), ("whole time", 2), ("executive director", 2),
                ("non-executive", 3), ("nominee", 3), ("independent", 4))


def _board_rank(designation: str) -> int:
    lowered = designation.lower()
    return min((rank for word, rank in _BOARD_ORDER if word in lowered), default=5)


def _company(n: _Note) -> None:
    """Promoters and board first (the bank's order), then the business, its strengths and strategies, all quoted."""
    n.section("The company, in the offer document's words")
    n.para("Quoted from the offer document and cut at a sentence end: these are the issuer's statements, not the "
           "bank's view. The number in brackets gives the page (annex).", size=8.5, color=GREY)
    n.para("Promoters and board (F)", bold=True, size=9, keep_next=True)
    promoters = n.text("rhp.promoters")
    n.para(f"Promoters: {promoters}{n.cite('rhp.promoters')}" if promoters
           else "Promoters: not found in the offer document.", size=9)
    board = sorted(((name, fact) for name, fact in n.r.facts.by_row("rhp.directors").items()
                    if fact.usable and isinstance(fact.value, str)), key=lambda item: (_board_rank(str(item[1].value)), item[0]))
    if board:
        rows = []
        for name, fact in board:
            since = n.record_note(f"rhp.directors#{name}") or ""
            day = since.removeprefix("director since ").strip()
            try:
                day = _day(date.fromisoformat(day)) if day else "not stated"
            except ValueError:
                pass
            rows.append([name + n.cite(f"rhp.directors#{name}"), str(fact.value), day])
        n.table(["Director", "Designation", "On the board since"], [5.6, 7.8, 4.0], rows, bold_first=True)
        independent = sum("independent" in str(f.value).lower() for _, f in board)
        n.para(f"{len(board)} directors, of whom {independent} independent ({percent(Decimal(100 * independent) / len(board), 0)}) "
               "(C).", size=8.5, color=GREY)
    else:
        n.para("The board table was not found in 'Our Management'.", italic=True, size=9)
    business = n.listed("rhp.business_overview")
    n.para("Business (F)", bold=True, size=9, keep_next=True)
    if business:
        for key, text in business:
            n.para(_quoted(text) + n.cite(key), size=9)
    else:
        n.para("No overview paragraph was found in 'Our Business': the reviewer should read it in the RHP.",
               italic=True, size=9)
    for title, field_id in (("Strengths the issuer claims (F)", "rhp.strengths"),
                            ("Strategies the issuer states (F)", "rhp.strategies")):
        items = n.listed(field_id)
        n.para(title, bold=True, size=9, keep_next=True)
        if items:
            for key, text in items:
                n.para("- " + text + n.cite(key), size=9)
        else:
            n.para("Not found under its usual title in 'Our Business'.", italic=True, size=9)


def _industry(n: _Note) -> None:
    n.section(f"Industry outlook ({ADDED})")
    items = n.listed("rhp.industry_outlook")
    report = n.text("rhp.industry_report")
    if not items:
        n.para("No forecast for the Indian market could be quoted from the offer document's industry section: the "
               "reviewer should read 'Industry Overview' in the RHP.", italic=True, size=9)
    else:
        n.para("Forecasts for the Indian market, quoted from the offer document's industry section (F):", size=9)
        for key, text in items:
            n.para("- " + _quoted(text) + n.cite(key), size=9)
    if report:
        note = n.record_note("rhp.industry_report") or ""
        n.para(f"Source of the section: {_quoted(report)}{n.cite('rhp.industry_report')}"
               + (f"; {note}" if note else "") + " (F).", size=8.5)
        if "paid for by the issuer" in note:
            n.para("The issuer paid for this report, so its forecasts are not an independent view.", size=8.5,
                   italic=True)


def _risks(n: _Note) -> None:
    brief = n.r.ai_checks.risks if n.r.ai_checks else None
    if brief and brief.bullets:
        n.section("Key risks for the committee (AI, checked against the cited risk factors)", upper=False)
        for item in brief.bullets:
            refs = []
            for src in item.sources:
                page = f"p. {src.printed_page}" if src.printed_page else f"PDF p. {src.page}"
                refs.append(f"(Risk factor {src.risk_id}, RHP {page})")
            n.para(f"• (AI) {item.text} {' '.join(refs)}", size=9.5)
    n.section(f"Key risks, as the issuer ranks them ({ADDED})")
    items = n.listed("rhp.risk_factors")
    if not items:
        n.para("No numbered risk factor was found in the offer document's 'Risk Factors' section: the reviewer should "
               "read it in the RHP.", italic=True, size=9)
        return
    n.para(f"The first {len(items)} risk factors in the issuer's own order (F); the full list is in the offer "
           "document's 'Risk Factors' section.", size=8.5, color=GREY)
    for key, text in items:
        n.para(f"{key.rpartition('#')[2]}. {text}{n.cite(key)}", size=9)


def _points(n: _Note) -> None:
    """What the committee weighs, gathered from the sections above. Every point states its figures and its label;
    none is a recommendation."""
    points: list[tuple[str, str]] = []
    pe, median = n.metric("valuation.pe@cap#standard"), n.metric("valuation.peer_pe.median")
    premium = n.metric("valuation.premium_to_peer_median@cap")
    if pe is not None and median is not None and premium is not None:
        points.append(("C", f"At the cap the issue is priced at {times(pe)} earnings, against a listed-peer median of "
                            f"{times(median)}: a {'premium' if premium >= 0 else 'discount'} of {percent(abs(premium))}."))
    points.append(("C", house(f"Policy tests: {n.r.compliance.summary.headline.rstrip('.')}.")))
    points.append(("C", house(f"Findings: {_findings_line(n.r).rstrip('.')}.")))
    mf, insurers = n.num("anchor.mf_pct"), n.num("anchor.insurance_pct")
    if mf is not None or insurers is not None:
        points.append(("F", f"Anchor book: mutual funds took {percent(mf)} and insurers {percent(insurers)} of the "
                            "shares allocated to anchors."))
    points += [("C", p) for p in _financial_points(n)[:3]]
    litigation = n.text("rhp.litigation_summary")
    if litigation:
        # the summary is composed from the offer document's litigation table, not quoted, so it takes the house style
        points.append(("F", f"Outstanding litigation: {house(litigation.rstrip('.'))}{n.cite('rhp.litigation_summary')}."))
    risks = n.listed("rhp.risk_factors")
    if risks:
        points.append(("F", f"The issuer's first risk factor: {clip(risks[0][1], 240)}{n.cite(risks[0][0])}"))
    n.section("Points for the committee")
    n.para("Gathered by the engine from the sections above, each with its label. They are not a recommendation: "
           "whether to invest, and how much, is for the committee.", size=8.5, color=GREY)
    for tag, text in points:
        n.para(f"- {text} ({tag})", size=9)


def _issue_structure(n: _Note) -> None:
    n.section("Issue structure at the cap of the price band")
    spec = [("Anchor investors", "category.anchor_shares", "issue.category_amount.anchor@cap"),
            ("QIBs, net of anchor", "category.qib_net_shares", "issue.category_amount.qib_net@cap"),
            ("Non-institutional bidders", "category.nib_total_shares", None),
            ("Retail", "category.retail_shares", None),
            ("Employees", "category.employee_shares", "issue.category_amount.employee@cap"),
            ("Net offer", "category.net_offer_shares", None)]
    rows = []
    for label, key, amount in spec:
        shares = n.num(key)
        if shares is None and key != "category.net_offer_shares":
            continue
        rows.append([label, number(shares) + n.cite(key), crore(n.metric(amount)) if amount else ""])
    if not rows:
        n.para("The category split was not found in the documents.", italic=True)
        return
    n.table(["Category", "Shares (F)", "Amount (C)"], [6.4, 5.5, 5.5], rows, bold_first=True)


def _financials(n: _Note) -> None:
    n.section("Financial summary (restated, consolidated)")
    x = n.r.inputs
    periods = sorted({p for fid in ("rhp.revenue", "rhp.pat", "rhp.net_worth", "rhp.ebitda", "rhp.total_income")
                      for p in x.series(fid) if p.fiscal_year or p.stub or p.months is None}, key=lambda p: p.end)
    if not periods:
        n.para("No financial periods were found in the documents.", italic=True)
        return
    rows = []
    for label, fid in (("Revenue from operations", "rhp.revenue"), ("Total income", "rhp.total_income"),
                       ("EBITDA", "rhp.ebitda"), ("Profit after tax", "rhp.pat"), ("Net worth", "rhp.net_worth")):
        series = x.series(fid)
        if not series:
            continue
        rows.append([label + " (F)"] + [in_crore(series[p].value) if p in series else "-" for p in periods])
    for label, prefix in (("EBITDA margin", "fin.ebitda_margin@"), ("PAT margin", "fin.pat_margin@"),
                          ("Revenue growth", "fin.revenue_growth@"), ("PAT growth", "fin.pat_growth@"),
                          ("Return on net worth, closing", "fin.ronw_closing@")):
        values = [n.metric(prefix + p.label) for p in periods]
        if any(v is not None for v in values):
            rows.append([label + " (C)"] + [percent(v) if v is not None else "-" for v in values])
    n.table(["Rs crore unless stated"] + [p.label for p in periods], [4.6] + [12.8 / len(periods)] * len(periods),
            rows, bold_first=True)
    cagr_r = _first(n, "fin.revenue_cagr@")
    cagr_p = _first(n, "fin.pat_cagr@")
    if cagr_r is not None or cagr_p is not None:
        n.para(f"Compound annual growth over the full fiscal years: revenue {percent(cagr_r)}, PAT {percent(cagr_p)} (C).",
               size=8.5)
    _leverage_and_cash(n, periods)


def _leverage_and_cash(n: _Note, periods: list[PeriodLabel]) -> None:
    """Borrowings, cash generation and working capital, and the points a reviewer should look at, all from code."""
    cfo = n.r.inputs.series("rhp.cfo")
    rows: list[list[str]] = []
    for label, prefix, show in (
            ("Total borrowings (C)", "fin.total_borrowings@", in_crore), ("Net debt (C)", "fin.net_debt@", in_crore),
            ("Debt to equity (C)", "fin.debt_to_equity@", times),
            ("Interest coverage, EBITDA / finance costs (C)", "fin.interest_coverage@", times),
            ("Net cash from operating activities (F)", "", in_crore),
            ("Operating cash flow to PAT (C)", "fin.cfo_to_pat@", times),
            ("Inventory, days of revenue (C)", "fin.inventory_days@", number),
            ("Receivables, days of revenue (C)", "fin.receivable_days@", number)):
        if prefix:
            values = [n.metric(prefix + p.label) for p in periods]
        else:  # a fact from the cash flow statement, not a calculation
            values = [cfo[p].value if p in cfo else None for p in periods]
        if any(v is not None for v in values):
            rows.append([label] + [show(v) if v is not None else "-" for v in values])
    if not rows:
        return
    n.para("Leverage, cash generation and working capital", bold=True, size=9)
    n.table(["Rs crore unless stated"] + [p.label for p in periods], [4.6] + [12.8 / len(periods)] * len(periods),
            rows, bold_first=True)
    points = _financial_points(n)
    if points:
        n.para("Points for the reviewer (C), each computed from the figures above:", size=8.5, bold=True)
        for point in points:
            n.para("- " + point, size=8.5)


def _by_period(n: _Note, prefix: str) -> list[tuple[str, Decimal]]:
    """(period label, value) of a metric family, oldest first."""
    found = []
    for metric_id in n.r.calc.metrics:
        if metric_id.startswith(prefix) and (value := n.metric(metric_id)) is not None:
            label = metric_id.partition("@")[2]
            if (period := PeriodLabel.parse(label)) is not None:
                found.append((period, label, value))
    return [(label, value) for _, label, value in sorted(found, key=lambda item: item[0])]


def _when(label: str) -> str:
    """'FY2026' stays; a stub period's balance is dated: '3M to 2026-06-30' -> '30 June 2026'."""
    period = PeriodLabel.parse(label)
    return label if period is None or period.fiscal_year else _day(period.end)


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _financial_points(n: _Note) -> list[str]:
    """Deterministic observations: each states the figures it rests on, so a reviewer can check it in one look."""
    x, points = n.r.inputs, []
    pat, cfo = x.fiscal_years("rhp.pat"), x.fiscal_years("rhp.cfo")
    negative = [(p.label, cash, profit) for p, q in cfo.items() if p in pat
                and (cash := q.value) is not None and cash < 0 and (profit := pat[p].value) is not None and profit > 0]
    if negative:
        several = len(negative) > 1
        points.append(f"Operating cash flow was negative in {_and([label for label, _, _ in negative])} "
                      f"({_and([crore(cash) for _, cash, _ in negative])}) although the company reported a profit in "
                      f"{'each of those years' if several else 'that year'} "
                      f"({_and([crore(profit) for _, _, profit in negative])}).")
    stock = x.series("rhp.inventories")
    if len(stock) >= 2:
        latest_p, latest = list(stock.items())[-1]
        earlier = [(p, q) for p, q in stock.items() if p.fiscal_year and p != latest_p and q.value]
        if earlier and latest.value:
            low_p, low = min(earlier, key=lambda item: item[1].value or 0)
            if low.value and latest.value / low.value >= Decimal("1.5"):
                points.append(f"Inventories rose from {crore(low.value)} ({_when(low_p.label)}) to "
                              f"{crore(latest.value)} ({_when(latest_p.label)}), {indian(latest.value / low.value, 1)} "
                              "times.")
    days = _by_period(n, "fin.receivable_days@")
    if len(days) >= 2 and days[0][1] and days[-1][1] / days[0][1] >= Decimal("1.5"):
        points.append(f"Receivables went from {number(days[0][1])} days of revenue ({_when(days[0][0])}) to "
                      f"{number(days[-1][1])} days ({_when(days[-1][0])}).")
    contingent = _by_period(n, "fin.contingent_to_net_worth@")
    if contingent and contingent[-1][1] >= 10:
        amount = x.series("rhp.contingent_liabilities")
        latest_amount = list(amount.values())[-1].value if amount else None
        points.append(f"Contingent liabilities not provided for are {crore(latest_amount)}, "
                      f"{percent(contingent[-1][1])} of net worth (at {_when(contingent[-1][0])}).")
    gearing = _by_period(n, "fin.debt_to_equity@")
    if gearing and gearing[-1][1] > 1:
        points.append(f"Borrowings exceed net worth: debt to equity {times(gearing[-1][1])} "
                      f"({_when(gearing[-1][0])}).")
    return points


def _first(n: _Note, prefix: str) -> Decimal | None:
    """The value of the first usable metric whose id starts with prefix (a period-labelled family)."""
    for metric_id in sorted(n.r.calc.metrics):
        if metric_id.startswith(prefix) and (v := n.metric(metric_id)) is not None:
            return v
    return None


def _valuation(n: _Note) -> None:
    n.section("Valuation and listed peers")
    rows = []
    for label, a, b in (("Price to earnings, issuer (C)", "valuation.pe@floor#standard", "valuation.pe@cap#standard"),
                        ("Price to book value (C)", "valuation.pb@floor#standard", "valuation.pb@cap#standard"),
                        ("Price to sales (C)", "valuation.price_to_sales@floor", "valuation.price_to_sales@cap")):
        va, vb = n.metric(a), n.metric(b)
        if va is not None or vb is not None:
            rows.append([label, times(va), times(vb)])
    for label, key in (("Listed peers, P/E highest (C)", "valuation.peer_pe.highest"),
                       ("Listed peers, P/E average (C)", "valuation.peer_pe.average"),
                       ("Listed peers, P/E median (C)", "valuation.peer_pe.median"),
                       ("Listed peers, P/E lowest (C)", "valuation.peer_pe.lowest")):
        v = n.metric(key)
        if v is not None:
            rows.append([label, times(v), times(v)])
    low_premium = n.metric("valuation.premium_to_peer_median@floor")
    high_premium = n.metric("valuation.premium_to_peer_median@cap")
    if low_premium is not None or high_premium is not None:
        rows.append(["Premium or (discount) to the peer median (C)", percent(low_premium), percent(high_premium)])
    if rows:
        n.table(["Measure", "At the floor", "At the cap"], [8.4, 4.5, 4.5], rows, bold_first=True)
    else:
        n.para("No valuation measure could be computed from the documents.", italic=True)
    peers = [p for p in n.r.inputs.peers if not p.is_issuer]
    if peers:
        n.table(["Listed peer (F)", "P/E", "Diluted EPS (Rs)", "Revenue (Rs crore)"], [7.0, 3.0, 3.6, 3.8],
                [[p.name, times(p.pe.value), number(p.eps_diluted.value, 2),
                  number(p.revenue.value / CR, 2) if p.revenue.value is not None else "not available"]
                 for p in peers], bold_first=True)
        date_text = n.when("rhp.peers_price_date")
        if date_text:
            n.para(f"Peer prices are as on {date_text}{n.cite('rhp.peers_price_date')}.", size=8.5, color=GREY)


def _anchor(n: _Note) -> None:
    price, shares = n.num("anchor.price"), n.num("anchor.total_shares")
    book = n.r.calc.anchor
    if price is None and shares is None and book is None:
        return
    n.section("Anchor book")
    rows = [["Anchor allocation price (F)", rupees(price) + n.cite("anchor.price")],
            ["Shares allocated to anchors (F)", number(shares) + n.cite("anchor.total_shares")]]
    for label, key in (("Mutual funds, share of the book (F)", "anchor.mf_pct"),
                       ("Insurers, share of the book (F)", "anchor.insurance_pct")):
        v = n.num(key)
        if v is not None:
            rows.append([label, percent(v) + n.cite(key)])
    if book is not None:
        rows += _anchor_figures(n, book)
    n.table(None, [8.4, 9.0], rows, bold_first=True, keep_together=True)
    if book is not None:
        _anchor_investors(n, book)


def _counted(x: Decimal | None, one: str, many: str) -> str:
    return f"{number(x)} {one if x == 1 else many}"


def _anchor_figures(n: _Note, book: AnchorBook) -> list[list[str]]:
    """What the letter's lines add up to once the lines of one fund house or insurer are combined."""
    rows = [["Anchor investors (C)", f"{_counted(n.metric('anchor.book.investors'), 'investor', 'investors')} through "
             f"{_counted(Decimal(len(book.lines)), 'allocation line', 'allocation lines')}; a fund house or insurer "
             "that applied through several schemes counts once"]]
    for label, houses, accounts, house, scheme in (
            ("Mutual funds (C)", "mf_funds", "mf_schemes", ("fund house", "fund houses"), ("scheme", "schemes")),
            ("Life insurers (C)", "insurers", "insurance_schemes", ("insurer", "insurers"),
             ("scheme or account", "schemes or accounts"))):
        count = n.metric(f"anchor.participation.{houses}")
        if count:
            rows.append([label, f"{_counted(count, *house)} through {_counted(n.metric(f'anchor.participation.{accounts}'), *scheme)}"])
    held: list[str] = []
    for top in (5, 10):
        share = n.metric(f"anchor.concentration.top{top}_share")
        if len(book.investors) > top and share is not None:
            first = not held
            held.append(f"{top} largest {'investors ' if first else ''}hold {percent(share)}"
                        f"{' of the book' if first else ''}")
    if held:
        rows.append(["Concentration (C)", "The " + "; the ".join(held)])
    parts = [f"{ORIGIN_LABEL[origin].lower()} {percent(n.metric(f'anchor.origin.share@{origin}'))}"
             for origin in ORIGINS if book.with_origin(origin)]
    if parts:
        text = "; ".join(parts)
        rows.append(["Origin of the investors (C)", text[:1].upper() + text[1:]])
    return rows


def _anchor_investors(n: _Note, book: AnchorBook) -> None:
    top = book.investors[:10]
    n.table(["Largest anchor investors (C)", "Category", "Origin", "Shares", "Share"], [5.6, 4.5, 3.2, 2.1, 2.0],
            [[i.label, CATEGORY_LABEL[i.category], ORIGIN_LABEL[i.origin] + (" (R)" if i.decided_by_reviewer else ""),
              number(n.metric(f"anchor.investor.shares@{i.rank}")), percent(n.metric(f"anchor.investor.share@{i.rank}"))]
             for i in top], keep_together=True)
    if len(book.investors) > len(top):
        n.para(f"{len(book.investors) - len(top)} further investors are listed on the Anchor Investors sheet of the "
               "Working workbook.", size=8.5, color=GREY)
    unknown = book.with_origin("unclassified")
    if unknown:
        several = len(unknown) > 1
        n.para(f"Origin not classified: {_and([i.label for i in unknown])}. Nothing in "
               f"{'their names shows whether they are' if several else 'its name shows whether it is'} domestic or "
               f"foreign, so {'their shares are' if several else 'its share is'} shown apart from both until a "
               "reviewer decides.", size=8.5, color=GREY)


def _application(n: _Note) -> None:
    n.section("Proposed application and expected allotment")
    a = n.metric("allotment.application_amount#standard")
    s = n.metric("allotment.application_shares#standard")
    if a is None or s is None:
        n.para("No application has been entered: the reviewer must enter an amount or a share count before the "
               "allotment can be shown.", italic=True)
        return
    n.table(None, [8.4, 9.0], [
        ["Application, whole lots (C)", f"{number(s)} shares · {crore(a)}"],
        ["As a share of post-issue capital (C)", percent(n.metric("allotment.application_pct_post#standard"), 4)],
        ["Lowest QIB subscription the bid allows (C)", times(n.metric("allotment.min_feasible_subscription"))],
    ], bold_first=True)
    rows = []
    for mult in (10, 25, 50, 75, 100, 150, 200):
        sh = n.metric(f"allotment.shares@{mult}x#standard")
        if sh is None:
            continue
        rows.append([f"{mult}x", number(sh), percent(n.metric(f"allotment.pct_post@{mult}x#standard"), 4),
                     crore(n.metric(f"allotment.face_value@{mult}x#standard"), 4)])
    if rows:
        n.table(["QIB subscription (C)", "Expected allotment (shares)", "Share of post-issue capital",
                 "Face value of the allotment"], [3.6, 4.6, 4.6, 4.6], rows, bold_first=True)
    n.para("Allotment at each subscription level assumes " + _assumptions(n) + ".", size=8.5, color=GREY)


def _assumptions(n: _Note) -> str:
    from ipo_note.calc.allotment import ASSUMPTIONS

    return str(ASSUMPTIONS).rstrip(".")


def _policy(n: _Note) -> None:
    n.section("Policy and regulatory tests")
    c = n.r.compliance.summary
    n.para(house(f"{c.headline}. Policy: {c.policy_name}")
           + (f", version {c.policy_version}" if c.policy_version else "") + ".", size=8.5)
    rows, fills = [], {}
    for i, t in enumerate(n.r.compliance.tests):
        if t.status in (ComplianceStatus.NOT_APPLICABLE, ComplianceStatus.MONITORING):
            continue
        parts = [house(t.actual)] if t.actual else []
        if t.condition and t.status is ComplianceStatus.CONDITIONAL:
            parts.append(f"Condition: {house(t.condition)}")
        if t.reviewer_note:  # the reviewer's own words, as written, last
            parts.append(f"Reviewer: {t.reviewer_note}")
        detail = " ".join(p if i == len(parts) - 1 or p.endswith((".", "?", "!")) else f"{p}."
                          for i, p in enumerate(parts))
        rows.append(["-" if t.test_id.startswith("NOT-SPECIFIED") else t.test_id, t.title, house(t.threshold),
                     t.status.value.replace("_", " "), detail])
        fills[(len(rows) - 1, 3)] = STATUS_FILL.get(t.status, "EEEEEE")
    if rows:
        n.table(["Test", "Rule", "Threshold", "Result", "Detail"], [2.2, 4.2, 3.6, 2.2, 5.2], rows, fills)
    skipped = sum(1 for t in n.r.compliance.tests if t.status in (ComplianceStatus.NOT_APPLICABLE,
                                                                   ComplianceStatus.MONITORING))
    if skipped:
        n.para(f"{skipped} further rule(s) do not apply to this issue or apply only after listing; they are listed "
               "in the Working workbook.", size=8.5, color=GREY)


def _findings(n: _Note) -> None:
    n.section("Open findings for the reviewer")
    recon = n.r.reconciliation
    if recon is not None:
        n.para(f"The bank's own working, note and exposure deck were checked against this note's figures. "
               f"{house(recon.headline)}. Each difference is listed with its explanation on the Reconciliation sheet of the "
               "Working.", size=9)
    open_items: list[ExceptionRecord] = [e for e in n.r.exceptions if e.needs_attention]
    if not open_items:
        n.para("No finding needs a reviewer's attention.", size=9)
        return
    shown = [e for e in open_items if e.severity in ("critical", "major")]
    rows = [[e.severity, e.category.label, house(e.title[:1].upper() + e.title[1:])] for e in shown]
    fills = {(i, 0): SEVERITY_FILL[e.severity] for i, e in enumerate(shown)}
    if rows:
        n.table(["Severity", "Kind", "Finding"], [2.0, 4.0, 11.4], rows, fills)
    rest = len(open_items) - len(shown)
    if rest:
        n.para(f"{rest} minor finding(s) are not listed here; the exception report has every finding, with its "
               "evidence and the options for resolving it.", size=8.5, color=GREY)


def _signoff(n: _Note) -> None:
    n.section("Recommendation and sign-off")
    n.para("The recommendation and the amount to be invested are for the committee to decide. This note sets out the "
           "facts, the calculations and the policy tests; it does not recommend an investment.", size=9)
    n.table(["Role", "Name", "Signature", "Date"], [4.0, 5.4, 4.6, 3.4],
            [["Prepared by (maker)", "", "", ""], ["Checked by", "", "", ""], ["Approved by", "", "", ""]],
            bold_first=True)
    t = n.trail
    if t is None:
        n.para("Audit trail: none attached. This copy was written outside the review workflow, so no sign-off can be "
               "recorded against it.", size=8.5, color=GREY)
    elif not t.intact or not t.head:
        n.para("Audit trail check FAILED when this version was written"
               + (f": {t.problem}" if t.problem else "") + ". Do not sign this copy.", size=9, bold=True)
    else:
        n.para(f"Audit trail when this version was written: entry {t.entries}, hash {t.head}. To show that the trail "
               f"still holds it: ipo-note audit verify --expect {t.entries}:{t.head}", size=8, color=GREY)


def _annex(n: _Note) -> None:
    n.heading("Annex: sources and labels")
    n.table(["Label", "Meaning"], [2.0, 15.4], [[k, v] for k, v in TAGS.items()], bold_first=True)
    if n.sources:
        n.table(["No.", "Fact", "Document and page"], [1.2, 6.6, 9.6],
                [[str(s.number), s.key, s.where] for s in n.sources])
    checks = n.r.ai_checks
    if checks:
        parts = []
        if n.r.narrative:
            parts.append("The AI summary in In brief uses public facts. Every figure was checked against them.")
        if checks.risks:
            parts.append("The AI risk brief cites the issuer's risk factors. Code checked each quote and figure."
                         if checks.risks.bullets else "No AI risk bullet passed the checks. The brief was omitted.")
        if checks.second_reader:
            parts.append("An AI second reader checked public pages. Its readings never enter the working. "
                         "Any AI proposal is for review only.")
        model = " ".join(parts)
    elif n.r.narrative is not None:
        model = ("One paragraph, In brief, was drafted by a language model from public facts and is labelled AI; every "
                 "figure in it was checked against those facts. Every other narrative section quotes the offer "
                 "document, cut at a sentence end.")
    else:
        model = ("No language model has written any text in this note: the narrative sections quote the offer "
                 "document, cut at a sentence end.")
    n.para("Calculated figures are live formulas in the Working workbook issued with this note, which also lists the "
           f"inputs, formulas and the Excel recalculation check. {model}", size=8.5, color=GREY)


# --------------------------------------------------------------------------------------------- outputs


def _compose(result: RunResult, trail: AuditStamp | None) -> _Note:
    n = _Note(result, trail)
    _header(n)
    _banner(n)
    _summary(n)
    _company(n)
    _industry(n)
    _issue_structure(n)
    _financials(n)
    _valuation(n)
    _anchor(n)
    _risks(n)
    _application(n)
    _policy(n)
    _findings(n)
    _points(n)
    _signoff(n)
    _annex(n)
    n.doc.core_properties.title = f"IC note · {result.inputs.company or 'issuer'}"
    n.doc.core_properties.author = FROM
    return n


def build_note(result: RunResult, *, trail: AuditStamp | None = None) -> DocxDocument:
    return _compose(result, trail).doc


@dataclass(frozen=True)
class NoteSource:
    number: int
    key: str  # the fact the marker [number] stands for
    where: str


@dataclass(frozen=True)
class NoteContent:
    """The note as a screen shows it: the same blocks, in the same order, as the Word file, and the sources behind
    its [n] markers."""

    blocks: list[dict[str, object]]
    sources: list[NoteSource]
    tags: dict[str, str]


def note_content(result: RunResult, *, trail: AuditStamp | None = None) -> NoteContent:
    n = _compose(result, trail)
    return NoteContent(n.blocks, [NoteSource(s.number, s.key, s.where) for s in n.sources], dict(TAGS))


def note_name(result: RunResult) -> str:
    return _SAFE.sub("_", f"IC_Note_{result.inputs.company or 'issuer'}_{result.as_of.isoformat()}")


@dataclass(frozen=True)
class NoteOutput:
    docx: Path
    pdf: Path | None
    pages: int | None
    note: str


def write_note(result: RunResult, folder: Path, *, pdf: bool = True, trail: AuditStamp | None = None) -> NoteOutput:
    """Save the note as .docx; with pdf, have Word open it, refresh its page fields and export the PDF."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (note_name(result) + ".docx")
    build_note(result, trail=trail).save(str(path))
    if not pdf:
        return NoteOutput(path, None, None, "saved without the PDF")
    exported = export_pdf(path)
    return NoteOutput(path, exported.pdf, exported.pages, exported.note)
