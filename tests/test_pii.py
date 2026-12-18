from ipo_note.ingest import pii


def _aadhaar_like(valid: bool) -> str:
    """A 12-digit number that does (or does not) pass the Verhoeff check, built at run time."""
    base = "23456789012"
    for last in "0123456789":
        candidate = base + last
        if pii.verhoeff_valid(candidate) is valid:
            return candidate
    raise AssertionError("unreachable")


def test_verhoeff_known_values():
    assert pii.verhoeff_valid("2363")  # textbook example: 236 with check digit 3
    assert not pii.verhoeff_valid("2364")


def test_email_pan_and_aadhaar_are_counted_not_returned():
    valid = _aadhaar_like(True)
    text = f"Contact investor.desk@example.com, PAN ABCPE1234F, id {valid[:4]} {valid[4:8]} {valid[8:]}."
    counts = pii.scan(text)
    assert counts == {"email": 1, "pan": 1, "aadhaar": 1}
    assert all(isinstance(v, int) for v in counts.values())


def test_aadhaar_needs_a_valid_checksum():
    invalid = _aadhaar_like(False)
    assert "aadhaar" not in pii.scan(f"Reference {invalid}")


def test_year_runs_are_not_aadhaar():
    # Column headers such as "2026 2025 2024" are common in filings.
    assert "aadhaar" not in pii.scan("Fiscal 2026 2025 2024 and 2023 2022 2021")


def test_company_pan_fourth_letter_rules():
    assert pii.scan("PAN AAACD1234E")["pan"] == 1  # company (C)
    assert "pan" not in pii.scan("Code AAAXD1234E")  # X is not a valid holder type


def test_phone_patterns_and_amounts():
    counts = pii.scan("Call +91 98765 43210 or 022-2659 8100. Amount 9,876,543,210 and 1234567890.")
    assert counts.get("phone") == 2
    assert "phone" not in pii.scan("Revenue was 9876543210.50 in fiscal 2026")


def test_mask_replaces_every_kind():
    valid = _aadhaar_like(True)
    text = f"mail a.b@example.com pan ABCPE1234F id {valid} phone +91 98765 43210"
    masked = pii.mask(text)
    assert "[email]" in masked and "[pan]" in masked and "[aadhaar]" in masked and "[phone]" in masked
    assert "example.com" not in masked and valid not in masked
