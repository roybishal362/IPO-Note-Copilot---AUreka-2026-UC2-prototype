"""Credit ratings as each Indian agency prints them, and the policy test on them (synthetic strings only)."""

from __future__ import annotations

from datetime import date

import pytest

from ipo_note.policy.ratings import assess, at_least, parse_rating, rating_span, weakest
from ipo_note.records import ComplianceStatus as S

AS_OF = date(2026, 10, 15)


@pytest.mark.parametrize("text, agency, grade, outlook", [
    ("CRISIL A-/Stable (Reaffirmed)", "CRISIL", "A-", "stable"),
    ("Crisil A-/Positive", "CRISIL", "A-", "positive"),
    ("[ICRA]BBB+ (Stable)", "ICRA", "BBB+", "stable"),
    ("CARE BBB+; Stable", "CARE", "BBB+", "stable"),
    ("IND BBB+/Stable", "India Ratings", "BBB+", "stable"),
    ("BWR BBB+ (Stable)", "Brickwork", "BBB+", "stable"),
    ("ACUITE BBB+ | Stable", "Acuite", "BBB+", "stable"),
    ("Acuité BB | Stable | Upgraded", "Acuite", "BB", "stable"),
    ("IVR BBB+/Stable Outlook", "Infomerics", "BBB+", "stable"),
    ("A long-term rating of CRISIL AA-/Negative", "CRISIL", "AA-", "negative"),
])
def test_every_agency_format(text, agency, grade, outlook):
    r = parse_rating(text)
    assert (r.agency, r.grade, r.outlook) == (agency, grade, outlook)


def test_short_term_grades_are_not_long_term_a():
    r = parse_rating("CRISIL A1+")
    assert r.grade is None and r.short_term == "A1+"
    both = parse_rating("CARE A; Stable / CARE A1")
    assert both.grade == "A" and both.short_term == "A1"


def test_flags_that_change_the_meaning_of_a_grade():
    assert parse_rating("Provisional CARE A- (CE); Stable").provisional
    assert parse_rating("Provisional CARE A- (CE); Stable").credit_enhanced
    assert parse_rating("CRISIL AA-(SO)/Stable").structured
    assert parse_rating("CARE BBB-; Stable; ISSUER NOT COOPERATING*").issuer_not_cooperating
    assert not parse_rating("CARE BBB-; Stable (Inc. assigned)").issuer_not_cooperating  # "Inc." is not INC
    assert parse_rating("IND A-/Rating Watch with Negative Implications").watch == "negative"
    assert parse_rating("CARE BBB+ (RWD)").watch == "developing"
    assert parse_rating("IND A-/Rating Watch with Negative Implications").outlook is None
    withdrawn = parse_rating("Rating withdrawn")
    assert withdrawn is not None and withdrawn.withdrawn and withdrawn.grade is None
    assert parse_rating("no rating here") is None
    assert parse_rating("Ind AS financial statements") is None  # "Ind" is not India Ratings


def test_scale_and_weakest():
    assert at_least("BBB+", "BBB-") and at_least("BBB-", "BBB-") and not at_least("BB+", "BBB-")
    assert weakest([parse_rating("CRISIL A/Stable"), parse_rating("CARE BBB+; Stable")]).grade == "BBB+"


def test_rating_span_drops_label_and_regulator_columns():
    line = "Long Term Rating Crisil A-/Stable (Reaffirmed) RBI"
    start, end = rating_span(line)
    assert line[start:end] == "Crisil A-/Stable (Reaffirmed)"
    assert rating_span("Total Bank Loan Facilities Rated Rs.500 Crore") is None


@pytest.mark.parametrize("text, expected, words", [
    ("CRISIL A-/Stable", S.COMPLIANT, "at or above"),
    ("CRISIL BBB-/Stable", S.COMPLIANT, "at or above"),  # at the minimum is enough
    ("CRISIL BB+/Stable", S.BREACHED, "below the minimum"),
    ("CRISIL BBB-/Negative", S.BREACHED, "at the minimum grade"),
    ("CRISIL A/Negative", S.MANUAL_REVIEW, "outlook is negative"),  # literal wording fails, purpose may not
    ("CRISIL BBB/Positive", S.MANUAL_REVIEW, "outlook is positive"),
    ("CARE BBB; Stable; ISSUER NOT COOPERATING", S.MANUAL_REVIEW, "not cooperating"),
    ("CARE A (CE); Stable", S.MANUAL_REVIEW, "credit enhancement"),
    ("Provisional CRISIL A/Stable", S.MANUAL_REVIEW, "provisional"),
    ("IND A/Rating Watch with Negative Implications", S.MANUAL_REVIEW, "watch"),
    ("CRISIL A1+", S.MANUAL_REVIEW, "short-term"),
    ("CRISIL A", S.MANUAL_REVIEW, "no outlook"),
    ("CRISIL A-/Stable (Withdrawn)", S.MANUAL_REVIEW, "withdrawn"),
])
def test_assessment_against_a_bbb_minus_stable_rule(text, expected, words):
    status, note = assess(parse_rating(text), "BBB-", ("stable",), rated_on=date(2026, 8, 14), as_of=AS_OF,
                          max_age_days=365)
    assert status is expected and words in note


def test_stale_rating_goes_to_manual_review():
    status, note = assess(parse_rating("CRISIL A/Stable"), "BBB-", ("stable",), rated_on=date(2025, 8, 1),
                          as_of=AS_OF, max_age_days=365)
    assert status is S.MANUAL_REVIEW and "more than 365 days" in note
    status, _ = assess(None, "BBB-", ("stable",), rated_on=None, as_of=AS_OF, max_age_days=365)
    assert status is S.MANUAL_REVIEW
