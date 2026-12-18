"""The anchor book: names, grouping into investors, origin, concentration, and the checks against the letter's own figures.

The book is the synthetic one in anchor_fixtures (twelve lines, nine investors, 1,000,000 shares at ₹200): every figure
below can be checked by hand, and the name rules are injected so nothing depends on the packaged lists.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from anchor_fixtures import BOOK, PRICE, RULES, TOTAL, anchor_inputs, letter_pages, line, lines, stated
from calc_fixtures import D, q
from helpers import pdftext
from test_pipeline import demo_documents, request

from ipo_note.calc.anchor import (
    UNCLASSIFIED_MAJOR_PCT,
    build_investors,
    classify,
    clean,
    investor_key,
    stem,
)
from ipo_note.calc.engine import compute
from ipo_note.calc.inputs import ReviewerInputs
from ipo_note.config.loader import default_anchor_rules, load_profile
from ipo_note.extract.anchor import extract_anchor_letter, letter_categories
from ipo_note.extract.base import TextIndex
from ipo_note.pipeline import assemble
from ipo_note.records import DocType, ExceptionCategory, MetricStatus
from ipo_note.settings import load_settings
from ipo_note.verify.facts import DocumentFields


def run(x=None, r=None, rules=RULES):
    return compute(x or anchor_inputs(), r or ReviewerInputs(), policy=None, bank=None, board="mainboard",
                   anchor_rules=rules)


def failed(result) -> set[str]:
    """The anchor checks that did not pass (other checks of the demo issuer are not what these tests are about)."""
    return {c.check_id for c in result.failed_checks if c.check_id.startswith("anchor.")}


def close(a, b) -> bool:
    return a is not None and b is not None and abs(a - b) < D("1e-20")


@pytest.fixture(scope="module")
def result():
    return run()


@pytest.fixture(scope="module")
def profile():
    return load_profile(load_settings({"IPO_NOTE_PROFILE": "demo"}))


@pytest.fixture(scope="module")
def ruled(profile):
    """The demo profile with this module's own name rules, so a finding does not depend on the packaged lists."""
    return replace(profile, anchor_rules=RULES)


# ------------------------------------------------------------------------------------------------ names


@pytest.mark.parametrize("printed", [
    "SIGMA LIFE INDIA TRUSTEE LTDA/C SIGMA POWER & INFRA FUND",      # no space at all
    "SIGMA LIFE INDIA TRUSTEE LTD-A/C SIGMA POWER & INFRA FUND",     # a hyphen
    "SIGMA LIFE INDIA TRUSTEE LTD - A/C SIGMA POWER & INFRA FUND",
    "SIGMA LIFE INDIA TRUSTEE LTD\x02A/C SIGMA POWER & INFRA FUND",  # the text layer's own mark for a hyphen
    "SIGMA LIFE INDIA TRUSTEE LTD A/C SIGMA POWER & INFRA FUND",
    "Sigma Life India Trustee Ltd. A/c. Sigma Power & Infra Fund",   # lower case, dots
    "SIGMA LIFE INDIA TRUSTEE LTD\n A/C SIGMA POWER & INFRA FUND",   # wrapped
])
def test_one_trustee_account_however_the_letter_prints_it(printed):
    assert stem(printed) == "SIGMA LIFE INDIA TRUSTEE LTD"
    assert clean(printed).endswith("A/C SIGMA POWER AND INFRA FUND")


def test_a_fund_house_is_the_name_up_to_mutual_fund():
    assert stem("RHO MUTUAL FUND-RHO CONSERVATIVE HYBRID FUND") == "RHO MUTUAL FUND"
    assert stem("TAU SUN LIFE MUTUAL FUND - APEX EQUITY LONG-SHORT FUND") == "TAU SUN LIFE MUTUAL FUND"
    assert stem("KAPPA MUTUAL FUND TRUSTEE LIMITED A/C KAPPA MUTUAL FUND A/C KAPPA INNOVATION FUND") == "KAPPA MUTUAL FUND"
    assert stem("UPSILON GLOBAL FUNDS - UPSILON INDIA EQUITY PORTFOLIO") == "UPSILON GLOBAL FUNDS"
    assert stem("CHI INFRASTRUCTURE FUND") == "CHI INFRASTRUCTURE FUND"  # nothing to cut


def test_names_are_compared_in_one_plain_form():
    assert clean("Psi Infrastructure & Economic Reform Fund") == "PSI INFRASTRUCTURE AND ECONOMIC REFORM FUND"
    assert clean("  IOTA   VENTURES\tL.L.C.  ") == "IOTA VENTURES LLC"
    assert clean("FUND (SERIES 2), THE") == "FUND SERIES 2 THE"


def test_mutual_funds_and_insurers_share_a_house_by_their_first_word_and_nothing_else_does():
    assert investor_key("mutual_fund", "KAPPA MUTUAL FUND") == investor_key("mutual_fund", "KAPPA TRUSTEE LIMITED")
    assert investor_key("mutual_fund", "KAPPA MUTUAL FUND") == "mutual_fund:KAPPA"
    assert investor_key("insurance", "KAPPA MAX LIFE INSURANCE LIMITED") == "insurance:KAPPA"  # not the same investor
    assert investor_key("insurance", "THE LAMBDA INDIA ASSURANCE COMPANY") == "insurance:LAMBDA"
    assert investor_key("other", "UPSILON GLOBAL FUNDS") != investor_key("other", "UPSILON GLOBAL INDIA FUND")


# -------------------------------------------------------------------------------------------- classification


@pytest.mark.parametrize("letter_category, name, category, origin, why", [
    ("mutual_fund", "ACME GLOBAL INDIA FUND PTE", "mutual_fund", "domestic", "table of domestic mutual funds"),
    ("insurance", "SOME LIFE INSURANCE LTD", "insurance", "domestic", "table of life insurers"),
    ("other", "DELTA ASIA OPPORTUNITIES PTE LTD", "fpi", "foreign", "'PTE'"),
    ("other", "IOTA VENTURES L.L.C.", "fpi", "foreign", "'LLC'"),
    ("other", "HONG KONG GROWTH TRUST", "fpi", "foreign", "'HONG KONG'"),
    ("other", "ZETA ACME GLOBAL FUNDS - INDIA FUND", "fpi", "foreign", "'ACME GLOBAL'"),
    ("other", "EPSILON ALTERNATIVE INVESTMENT FUND SERIES 2", "aif", "domestic", "alternative investment fund"),
    ("other", "OMEGA STATE BANK PENSION FUND", "other", "domestic", "'STATE BANK'"),
    ("other", "ETA GROWTH FUND", "other", "unclassified", "nothing in the name"),
])
def test_origin_is_proved_by_the_letters_tables_or_by_a_name_rule(letter_category, name, category, origin, why):
    verdict = classify(letter_category, clean(name), RULES)
    assert (verdict.category, verdict.origin) == (category, origin)
    assert why in verdict.basis


@pytest.mark.parametrize("name", ["ADEPTE FUND", "COMPTEL CAPITAL", "SPECTRUM PCCOLO FUND", "UNPCC FUND"])
def test_a_rule_matches_whole_words_never_a_piece_of_one(name):
    verdict = classify("other", clean(name), RULES)
    assert verdict.origin == "unclassified"


def test_a_name_that_is_both_foreign_and_indian_is_left_to_the_reviewer():
    verdict = classify("other", clean("ACME GLOBAL ALTERNATIVE INVESTMENT FUND"), RULES)
    assert (verdict.category, verdict.origin) == ("other", "unclassified")
    assert "'ACME GLOBAL'" in verdict.basis and "'ALTERNATIVE INVESTMENT FUND'" in verdict.basis


def test_the_reviewers_decision_beats_a_name_and_says_so():
    eta = clean("ETA GROWTH FUND")
    foreign = classify("other", eta, RULES, "foreign")
    assert (foreign.category, foreign.origin, foreign.basis) == ("fpi", "foreign", "decided by the reviewer")
    assert classify("other", eta, RULES, "domestic").category == "other"
    overruled = classify("other", clean("DELTA ASIA OPPORTUNITIES PTE LTD"), RULES, "domestic")
    assert (overruled.category, overruled.origin) == ("other", "domestic")  # no longer a foreign portfolio investor
    assert classify("other", eta, RULES, "maybe").origin == "unclassified"  # anything but the two answers is ignored


def test_the_packaged_rules_know_the_common_foreign_forms_and_leave_the_rest_alone():
    rules = default_anchor_rules()
    assert classify("other", clean("DELTA ASIA OPPORTUNITIES PTE LTD"), rules).origin == "foreign"
    assert classify("other", clean("SOME GROWTH TRUST"), rules).origin == "unclassified"
    assert classify("other", clean(f"{rules.foreign_institutions[0]} INDIA FUND"), rules).origin == "foreign"  # a listed name


# ------------------------------------------------------------------------------------- grouping into investors


def test_lines_become_investors_largest_first_and_ties_by_name(result):
    book = result.anchor
    assert [(i.rank, i.label, i.shares, len(i.lines)) for i in book.investors] == [
        (1, "ALPHA MUTUAL FUND", 250_000, 2), (2, "BETA TRUSTEE LTD", 150_000, 2),
        (3, "DELTA ASIA OPPORTUNITIES PTE LTD", 120_000, 1),
        (4, "GAMMA LIFE INSURANCE COMPANY LIMITED", 100_000, 2), (5, "IOTA VENTURES LLC", 100_000, 1),  # a tie
        (6, "EPSILON INDIA ALTERNATIVE INVESTMENT FUND", 90_000, 1), (7, "ETA GROWTH FUND", 80_000, 1),
        (8, "ZETA ACME GLOBAL FUNDS", 60_000, 1), (9, "OMEGA STATE BANK PENSION FUND", 50_000, 1)]
    assert book.total_shares == TOTAL and len(book.lines) == 12
    assert all(i.complete for i in book.investors)


def test_the_same_trustee_printed_two_ways_is_one_investor(result):
    beta = next(i for i in result.anchor.investors if i.label == "BETA TRUSTEE LTD")
    assert [ln.name for ln in beta.lines] == ["BETA TRUSTEE LTD-A/C BETA MULTICAP FUND",
                                              "BETA TRUSTEE LTD A/C BETA VALUE FUND"]


def test_an_investor_whose_lines_are_named_differently_is_shown_under_what_the_names_share():
    names = [(1, "PHI HYBRID LONG-SHORT FUND", 10, "mutual_fund"), (2, "PHI EQUITY LONG-SHORT FUND", 10, "mutual_fund")]
    (investor,) = build_investors(lines(names), {}, RULES)
    assert investor.label == "PHI" and len(investor.lines) == 2  # a tie between two names is not a majority


def test_category_and_origin_by_investor(result):
    by_label = {i.label: (i.category, i.origin) for i in result.anchor.investors}
    assert by_label == {
        "ALPHA MUTUAL FUND": ("mutual_fund", "domestic"), "BETA TRUSTEE LTD": ("mutual_fund", "domestic"),
        "DELTA ASIA OPPORTUNITIES PTE LTD": ("fpi", "foreign"), "IOTA VENTURES LLC": ("fpi", "foreign"),
        "ZETA ACME GLOBAL FUNDS": ("fpi", "foreign"), "GAMMA LIFE INSURANCE COMPANY LIMITED": ("insurance", "domestic"),
        "EPSILON INDIA ALTERNATIVE INVESTMENT FUND": ("aif", "domestic"),
        "OMEGA STATE BANK PENSION FUND": ("other", "domestic"), "ETA GROWTH FUND": ("other", "unclassified")}
    eta = next(i for i in result.anchor.investors if i.label == "ETA GROWTH FUND")
    assert not eta.decided_by_name and not eta.decided_by_reviewer
    assert next(i for i in result.anchor.investors if i.label == "IOTA VENTURES LLC").decided_by_name


# --------------------------------------------------------------------------------------------------- metrics


def test_each_investor_has_shares_share_and_amount_as_metrics(result):
    assert result.value("anchor.investor.shares@1") == 250_000
    assert result.value("anchor.investor.share@1") == D(25)
    assert result.value("anchor.investor.amount@1") == D(50_000_000)  # 2,50,000 shares at ₹200: ₹5 crore
    assert result.value("anchor.investor.shares@9") == 50_000 and result.value("anchor.investor.share@9") == D(5)
    shares = result.metrics["anchor.investor.shares@2"]
    assert shares.unit == "shares" and len(shares.inputs) == 2 and shares.note == "2 allocation lines"
    assert result.metrics["anchor.investor.amount@2"].unit == "rupee"
    assert result.metrics["anchor.investor.shares@3"].note == "1 allocation line"


def test_the_book_and_its_metrics_agree(result):
    book = result.anchor
    for investor in book.investors:
        assert result.value(f"anchor.investor.shares@{investor.rank}") == investor.shares
        assert close(result.value(f"anchor.investor.share@{investor.rank}"), book.share_of_book(investor))
    assert result.value("anchor.book.shares_listed") == TOTAL
    assert result.value("anchor.book.value_listed") == result.value("anchor.book.value_printed") == TOTAL * PRICE
    assert result.value("anchor.book.investors") == 9


def test_concentration_is_measured_on_investors_not_lines(result):
    assert result.value("anchor.concentration.top5_shares") == 720_000  # 250 + 150 + 120 + 100 + 100
    assert result.value("anchor.concentration.top5_share") == D(72)
    assert result.value("anchor.concentration.top10_share") == D(100)
    assert "only 9 investors" in result.metrics["anchor.concentration.top10_shares"].note
    assert result.metrics["anchor.concentration.top5_shares"].note is None


def test_category_and_origin_shares(result):
    expected = {"mutual_fund": 40, "insurance": 10, "aif": 9, "fpi": 28, "other": 13}
    for category, pct in expected.items():
        assert result.value(f"anchor.category.share@{category}") == D(pct), category
    assert {"domestic": 64, "foreign": 28, "unclassified": 8} == {
        o: int(result.value(f"anchor.origin.share@{o}")) for o in ("domestic", "foreign", "unclassified")}
    assert result.value("anchor.origin.shares@unclassified") == 80_000
    # the three origins make up the whole book, and so do the five categories
    assert sum(result.value(f"anchor.origin.shares@{o}") for o in ("domestic", "foreign", "unclassified")) == TOTAL
    assert sum(result.value(f"anchor.category.shares@{c}") for c in expected) == TOTAL


def test_participation_counts_houses_and_distinct_schemes(result):
    assert [result.value(f"anchor.participation.{k}") for k in ("mf_funds", "mf_schemes", "insurers",
                                                                "insurance_schemes")] == [2, 4, 1, 2]


def test_every_anchor_check_passes_against_the_letters_own_figures(result):
    checks = {k: c for k, c in result.checks.items() if k.startswith("anchor.")}
    assert set(checks) >= {"anchor.lines_add_to_total", "anchor.value_matches_printed", "anchor.mf_shares_match_letter",
                           "anchor.mf_share_matches_letter", "anchor.mf_count_matches_letter",
                           "anchor.mf_schemes_match_letter", "anchor.insurance_shares_match_letter",
                           "anchor.insurance_share_matches_letter", "anchor.insurance_count_matches_letter",
                           "anchor.insurance_schemes_match_letter"}
    assert all(c.passed for c in checks.values()), [k for k, c in checks.items() if not c.passed]


def test_the_figures_are_excel_formulas_over_the_lines(result):
    assert result.metrics["anchor.investor.shares@2"].excel == "SUM({0},{1})"
    assert result.metrics["anchor.investor.share@2"].excel == "({0}/{1})*100"
    assert result.metrics["anchor.investor.amount@2"].excel == "SUM({0},{1})"
    assert result.metrics["anchor.concentration.top5_shares"].excel == "SUM({0},{1},{2},{3},{4})"
    assert result.metrics["anchor.book.investors"].excel == "9"  # a count of investors is a count of inputs
    assert all(m.excel for k, m in result.metrics.items() if k.startswith("anchor."))


# ------------------------------------------------------------------------------- the reviewer's decisions


def test_a_reviewers_decision_moves_the_investor_and_the_shares_follow():
    decided = ReviewerInputs(anchor_origin=(("other:ETA GROWTH FUND", "foreign"),))
    result = run(r=decided)
    eta = next(i for i in result.anchor.investors if i.label == "ETA GROWTH FUND")
    assert (eta.category, eta.origin, eta.decided_by_reviewer) == ("fpi", "foreign", True)
    assert result.value("anchor.origin.share@foreign") == D(36)
    assert "anchor.origin.share@unclassified" not in result.metrics  # nothing is left undecided
    assert result.value("anchor.category.share@fpi") == D(36) and result.value("anchor.category.share@other") == D(5)


def test_a_decision_for_an_investor_that_is_not_in_the_book_changes_nothing():
    result = run(r=ReviewerInputs(anchor_origin=(("other:NO SUCH INVESTOR", "domestic"),)))
    assert result.value("anchor.origin.share@unclassified") == D(8)


def test_only_domestic_or_foreign_can_be_decided():
    with pytest.raises(ValueError, match="'domestic' or 'foreign'"):
        ReviewerInputs(anchor_origin=(("other:ETA GROWTH FUND", "maybe"),))


# -------------------------------------------------------------------------- when the letter and the lines differ


@pytest.mark.parametrize("figure, wrong, check", [
    ("mf_count", 3, "anchor.mf_count_matches_letter"),
    ("mf_schemes", 5, "anchor.mf_schemes_match_letter"),
    ("mf_shares", 400_001, "anchor.mf_shares_match_letter"),
    ("mf_pct", "40.01", "anchor.mf_share_matches_letter"),
    ("insurance_count", 2, "anchor.insurance_count_matches_letter"),
    ("insurance_schemes", 3, "anchor.insurance_schemes_match_letter"),
    ("insurance_shares", 99_999, "anchor.insurance_shares_match_letter"),
    ("insurance_pct", "9.99", "anchor.insurance_share_matches_letter"),
])
def test_a_figure_the_letter_states_that_the_grouping_does_not_give_is_a_failed_check(figure, wrong, check):
    result = run(anchor_inputs(anchor_stated=stated(**{figure: wrong})))
    assert failed(result) == {check}
    bad = next(c for c in result.failed_checks if c.check_id == check)
    assert bad.severity == "major" and "grouped into investors" in bad.note


def test_the_share_the_letter_prints_is_rounded_so_a_rounding_difference_is_not_a_failure():
    assert not failed(run(anchor_inputs(anchor_stated=stated(mf_pct="40.004"))))
    assert failed(run(anchor_inputs(anchor_stated=stated(mf_pct="40.006")))) == {"anchor.mf_share_matches_letter"}


def test_a_letter_that_states_nothing_cannot_be_checked_against_itself():
    result = run(anchor_inputs(anchor_stated={}))
    assert not [k for k in result.checks if k.endswith("_match_letter") or k.endswith("_matches_letter")]
    assert result.value("anchor.category.share@mutual_fund") == D(40)  # the analysis does not need the letter's figures


def test_lines_that_do_not_add_up_to_the_letters_total_are_reported():
    assert failed(run(anchor_inputs(anchor_shares=q(TOTAL + 1, "anchor shares", "shares")))) == {
        "anchor.lines_add_to_total"}


def test_an_amount_that_is_not_shares_times_the_price_is_reported():
    book = list(lines())
    book[3] = line(4, BOOK[3][1], 70_000, "mutual_fund", amount=70_000 * PRICE + 1)
    assert failed(run(anchor_inputs(anchor_lines=tuple(book)))) == {"anchor.value_matches_printed"}


# -------------------------------------------------------------------------------------------- awkward books


def test_a_line_whose_shares_could_not_be_read_makes_its_figures_not_computed_and_never_zero():
    book = list(lines())
    book[0] = line(1, BOOK[0][1], None, "mutual_fund", amount=None)
    result = run(anchor_inputs(anchor_lines=tuple(book)))
    alpha = next(i for i in result.anchor.investors if i.label == "ALPHA MUTUAL FUND")
    assert not alpha.complete and alpha.shares == 100_000  # only what was read is added up, and it is flagged
    assert result.metrics["anchor.investor.shares@" + str(alpha.rank)].status is MetricStatus.NOT_COMPUTED
    assert result.metrics["anchor.book.shares_listed"].status is MetricStatus.NOT_COMPUTED
    assert result.value("anchor.concentration.top5_share") is None


def test_one_investor_is_the_whole_book():
    book = [(1, "ONLY MUTUAL FUND - ONLY FUND", 500, "mutual_fund")]
    result = run(anchor_inputs(book, anchor_stated={}, anchor_shares=q(500, "anchor shares", "shares")))
    assert result.value("anchor.book.investors") == 1
    assert result.value("anchor.concentration.top5_share") == D(100)
    assert "only 1 investor" in result.metrics["anchor.concentration.top5_shares"].note.rstrip() \
        and not result.metrics["anchor.concentration.top5_shares"].note.endswith("investors")
    assert result.value("anchor.origin.share@domestic") == D(100) and "anchor.origin.shares@foreign" not in result.metrics


def test_a_letter_with_no_lines_has_no_anchor_analysis():
    result = run(anchor_inputs(anchor_lines=(), anchor_stated={}))
    assert result.anchor is None
    assert not [k for k in result.metrics if k.startswith("anchor.")]
    assert not [k for k in result.checks if k.startswith("anchor.") and k != "anchor.price_within_band"]


def test_the_packaged_rules_are_used_when_none_are_given():
    book = [(1, "DELTA ASIA OPPORTUNITIES PTE LTD", 500, "other"), (2, "SOME GROWTH TRUST", 500, "other")]
    result = run(anchor_inputs(book, anchor_stated={}, anchor_shares=q(1000, "anchor shares", "shares")), rules=None)
    assert result.value("anchor.origin.share@foreign") == D(50)
    assert result.value("anchor.origin.share@unclassified") == D(50)


# ----------------------------------------------------------------------------------- reading the letter


@pytest.fixture(scope="module")
def extraction():
    return extract_anchor_letter(TextIndex.build("ANCHOR-rich", pdftext(*letter_pages())))


def test_the_letter_is_read_line_by_line_with_its_wrapped_and_split_rows(extraction):
    assert extraction.result.problems == []
    assert [(t.kind, len(t.rows)) for t in extraction.tables] == [("all", 12), ("mutual_funds", 4), ("insurance", 2)]
    names = {r.serial: r.name for r in extraction.tables[0].rows}
    assert names[3] == "BETA TRUSTEE LTD-A/C BETA MULTICAP FUND"
    assert names[5] == "GAMMA LIFE INSURANCE COMPANY LIMITED A/C - GROUP FUND ONE"  # wrapped over two lines
    assert names[7] == "DELTA ASIA OPPORTUNITIES PTE LTD"  # the serial number alone on its line


def test_the_letters_own_tables_say_which_lines_are_mutual_funds_and_insurers(extraction):
    assert letter_categories(extraction.tables[0], extraction.tables) == (
        ["mutual_fund"] * 4 + ["insurance"] * 2 + ["other"] * 6)


def test_a_line_that_appears_in_neither_table_is_other_even_when_its_figures_match_another_line():
    pages = letter_pages([(1, "ONE FUND", 100, "other"), (2, "TWO MUTUAL FUND - TWO FUND", 100, "mutual_fund")])
    ex = extract_anchor_letter(TextIndex.build("ANCHOR-twin", pdftext(*pages)))
    assert letter_categories(ex.tables[0], ex.tables) == ["other", "mutual_fund"]


def test_every_line_is_a_cited_record_with_its_row_label(extraction):
    records = extraction.result.records
    shares = records["anchor.allocation_rows.shares#1. ALPHA MUTUAL FUND - ALPHA FLEXI CAP FUND"]
    assert shares.value == 150_000 and shares.unit == "shares" and shares.row_label.startswith("1. ALPHA")
    assert shares.citation is not None and shares.citation.quote
    amount = records["anchor.allocation_rows.amount#1. ALPHA MUTUAL FUND - ALPHA FLEXI CAP FUND"]
    assert amount.value == 150_000 * PRICE and amount.unit == "rupee" and amount.currency == "INR"
    category = records["anchor.allocation_rows.category#5. GAMMA LIFE INSURANCE COMPANY LIMITED A/C - GROUP FUND ONE"]
    assert category.value == "insurance"
    assert len([k for k in records if k.startswith("anchor.allocation_rows.shares#")]) == 12


# ------------------------------------------------------------------------------------- from letter to run


def rich_documents(pages=None):
    ex = extract_anchor_letter(TextIndex.build("ANCHOR-2", pdftext(*(pages or letter_pages()))))
    others = [d for d in demo_documents() if d.doc_type is not DocType.ANCHOR_LETTER]
    return [*others, DocumentFields("ANCHOR-2", DocType.ANCHOR_LETTER, ex.result.records)]


def test_the_letter_flows_through_the_pipeline_to_the_same_book(ruled):
    run_ = assemble(rich_documents(), ruled, request())
    assert [ln.name for ln in run_.inputs.anchor_lines][:3] == [
        "ALPHA MUTUAL FUND - ALPHA FLEXI CAP FUND", "ALPHA MUTUAL FUND - ALPHA SMALL CAP FUND",
        "BETA TRUSTEE LTD-A/C BETA MULTICAP FUND"]
    assert [ln.letter_category for ln in run_.inputs.anchor_lines] == ["mutual_fund"] * 4 + ["insurance"] * 2 + ["other"] * 6
    assert [(i.label, i.shares) for i in run_.calc.anchor.investors][:2] == [("ALPHA MUTUAL FUND", 250_000),
                                                                              ("BETA TRUSTEE LTD", 150_000)]
    assert run_.calc.value("anchor.concentration.top5_share") == D(72)
    assert not [c for c in run_.calc.failed_checks if c.check_id.startswith("anchor.")]
    assert run_.inputs.anchor_stated.keys() >= {"mf_shares", "mf_pct", "mf_count", "mf_schemes", "insurance_shares"}


def finding(run_, code):
    return next((e for e in run_.exceptions if e.code == code), None)


def test_an_investor_whose_origin_nothing_proves_is_a_finding_for_the_reviewer(ruled):
    found = finding(assemble(rich_documents(), ruled, request()), "anchor_origin")
    assert found is not None and found.category is ExceptionCategory.MISSING_FIELD
    assert found.severity == "minor" and not found.blocks_approval  # 8% of the book is under the 10% line
    assert found.subject == "reviewer.anchor_origin"
    assert "ETA GROWTH FUND (80,000 shares)" in found.detail and "8.00%" in found.detail
    assert found.title.startswith("1 anchor investor(s) not classified")
    assert "anchor.investor.shares@7" in found.evidence


def test_a_tenth_of_the_book_with_no_known_origin_is_a_major_finding(ruled):
    pages = [p.replace("IOTA VENTURES LLC", "IOTA VENTURES") for p in letter_pages()]
    found = finding(assemble(rich_documents(pages), ruled, request()), "anchor_origin")
    assert found.severity == "major" and "18.00%" in found.detail and UNCLASSIFIED_MAJOR_PCT == D(10)


def test_deciding_every_investor_closes_the_finding(ruled):
    undecided = assemble(rich_documents(), ruled, request())
    key = next(i.key for i in undecided.calc.anchor.investors if i.origin == "unclassified")
    decided = assemble(rich_documents(), ruled, request(reviewer=ReviewerInputs(anchor_origin=((key, "domestic"),))))
    assert finding(decided, "anchor_origin") is None
    assert decided.calc.value("anchor.origin.share@domestic") == D(72)
    assert decided.fingerprint != undecided.fingerprint  # the decision is part of what the run records


def test_a_letter_whose_lines_were_not_read_is_a_finding_not_a_silent_gap(profile):
    run_ = assemble(demo_documents(), profile, request())  # an anchor letter with its totals only
    found = finding(run_, "anchor_lines")
    assert run_.calc.anchor is None and found is not None and found.severity == "major"
    assert found.category is ExceptionCategory.MISSING_FIELD


def test_no_letter_means_no_anchor_finding_of_this_kind(profile):
    docs = [d for d in demo_documents() if d.doc_type is not DocType.ANCHOR_LETTER]
    run_ = assemble(docs, profile, request())
    assert finding(run_, "anchor_lines") is None and finding(run_, "anchor_origin") is None
    missing = f"document.{DocType.ANCHOR_LETTER.value}"
    assert [e.subject for e in run_.exceptions].count(missing) == 1  # the missing letter is reported once, as a document
