from decimal import Decimal

import pytest

from ipo_note.parse.numbers import (
    Kind,
    Unit,
    detect_unit,
    format_crore,
    format_indian,
    parse_number,
    round_half_up,
    rupees_to,
    to_decimal,
    to_rupees,
)


@pytest.mark.parametrize(
    ("raw", "kind", "value"),
    [
        ("85,12,014", Kind.NUMBER, Decimal("8512014")),
        ("12,174,046", Kind.NUMBER, Decimal("12174046")),
        ("1,234", Kind.NUMBER, Decimal("1234")),
        ("700", Kind.NUMBER, Decimal("700")),
        ("0.5", Kind.NUMBER, Decimal("0.5")),
        (".75", Kind.NUMBER, Decimal("0.75")),
        ("(1,234.50)", Kind.NUMBER, Decimal("-1234.50")),
        ("-12.5", Kind.NUMBER, Decimal("-12.5")),
        ("−42", Kind.NUMBER, Decimal("-42")),  # unicode minus
        ("₹ 2,00,000", Kind.NUMBER, Decimal("200000")),
        ("Rs. 410", Kind.NUMBER, Decimal("410")),
        ("Re.1", Kind.NUMBER, Decimal("1")),
        ("INR 1,000", Kind.NUMBER, Decimal("1000")),
        ("₹ (1,234)", Kind.NUMBER, Decimal("-1234")),
        ("12.50%", Kind.PERCENT, Decimal("12.50")),
        ("(3.2)%", Kind.PERCENT, Decimal("-3.2")),
        ("45.7x", Kind.MULTIPLE, Decimal("45.7")),
        ("14.84 times", Kind.MULTIPLE, Decimal("14.84")),
        ("[●]", Kind.PLACEHOLDER, None),
        ("[ • ]", Kind.PLACEHOLDER, None),
        ("NA", Kind.NULL, None),
        ("Nil", Kind.NULL, None),
        ("–", Kind.NULL, None),
        ("", Kind.NULL, None),
        ("12,34,5678", Kind.INVALID, None),  # broken grouping is never guessed
        ("1,2345", Kind.INVALID, None),
        ("12.3.4", Kind.INVALID, None),
        ("abc", Kind.INVALID, None),
    ],
)
def test_parse_number(raw, kind, value):
    parsed = parse_number(raw)
    assert parsed.kind is kind, parsed
    assert parsed.value == value


def test_placeholder_is_never_zero():
    parsed = parse_number("[●]")
    assert parsed.value is None and not parsed.ok
    with pytest.raises(ValueError):
        to_decimal("[●]")


def test_detect_unit_keeps_exception_clause():
    caption = detect_unit("(₹ in million, except per share data)")
    assert caption is not None
    assert caption.unit is Unit.MILLION
    assert caption.exceptions == "per share data"
    assert detect_unit("(in ₹ lakhs)").unit is Unit.LAKH
    assert detect_unit("Amounts in crores").unit is Unit.CRORE
    assert detect_unit("Revenue from operations") is None


def test_unit_conversion_round_trip():
    rupees = to_rupees(Decimal("852.09222"), Unit.CRORE)
    assert rupees == Decimal("8520922200.00000")
    assert rupees_to(rupees, Unit.MILLION) == Decimal("8520.9222")
    assert rupees_to(to_rupees(Decimal("1"), Unit.BILLION), Unit.CRORE) == Decimal("100")


@pytest.mark.parametrize(
    ("value", "places", "text"),
    [
        (Decimal("12345678.9"), 2, "1,23,45,678.90"),
        (Decimal("999"), 0, "999"),
        (Decimal("1000"), 0, "1,000"),
        (Decimal("100000"), 2, "1,00,000.00"),
        (Decimal("-2500000.555"), 2, "-25,00,000.56"),
        (Decimal("-0.001"), 2, "0.00"),
    ],
)
def test_format_indian(value, places, text):
    assert format_indian(value, places) == text


def test_round_half_up_and_crore():
    assert round_half_up(Decimal("2.675"), 2) == Decimal("2.68")  # binary floats would give 2.67
    assert round_half_up(Decimal("-2.675"), 2) == Decimal("-2.68")
    assert format_crore(Decimal("5958409800")) == "₹595.84 cr"
