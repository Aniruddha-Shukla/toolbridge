"""Unit tests for gateway/pii: what each recognizer finds, and the masked formats.

No database needed. The wider measurement (precision and recall on 100 labelled strings)
is evals/score_pii.py; these tests pin down specific behaviour that must never change.
"""

import pytest

from gateway.pii import verhoeff

# A fake Aadhaar: starts with 0 (never issued), correct Verhoeff check digit.
AADHAAR = "01234567890" + verhoeff.check_digit("01234567890")


def kinds_found(masker, text: str) -> list[tuple[str, str]]:
    return sorted((hit.entity_type, text[hit.start : hit.end]) for hit in masker.find(text))


@pytest.mark.parametrize(
    "written",
    [
        AADHAAR,
        f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}",
        f"{AADHAAR[:4]}-{AADHAAR[4:8]}-{AADHAAR[8:]}",
    ],
)
def test_aadhaar_with_a_valid_check_digit_is_found_in_every_layout(masker, written):
    assert kinds_found(masker, f"Aadhaar {written} on file") == [("IN_AADHAAR", written)]


def test_twelve_digits_with_a_wrong_check_digit_are_not_aadhaar(masker):
    wrong = AADHAAR[:-1] + str((int(AADHAAR[-1]) + 1) % 10)
    assert kinds_found(masker, f"Reference {wrong}") == []


def test_aadhaar_inside_a_longer_number_is_not_found(masker):
    assert kinds_found(masker, f"Account 9{AADHAAR}") == []


@pytest.mark.parametrize("pan", ["ABCPK1234F", "AAACB2230M", "abcpk1234f"])
def test_pan_is_found(masker, pan):
    assert kinds_found(masker, f"PAN: {pan}.") == [("IN_PAN", pan)]


@pytest.mark.parametrize(
    "not_a_pan",
    [
        "ABCDE1234F",  # 4th letter D is not a PAN holder type
        "29ABCPK1234F1Z5",  # a GSTIN: contains a PAN, but it is part of a longer code
        "ORDER12345",
    ],
)
def test_pan_look_alikes_are_not_pan(masker, not_a_pan):
    assert kinds_found(masker, f"Code {not_a_pan} here") == []


@pytest.mark.parametrize(
    "mobile",
    [
        "+919812345678",
        "+91 9812345678",
        "+91-9812345678",
        "9812345678",
        "98123 45678",
        "6000012345",
    ],
)
def test_indian_mobile_numbers_are_found(masker, mobile):
    assert kinds_found(masker, f"Call {mobile} today") == [("IN_MOBILE", mobile)]


@pytest.mark.parametrize(
    "not_a_mobile",
    [
        "5812345678",  # mobile numbers start with 6-9
        "0821 2345678",  # a Mysuru landline
        "98123456789",  # 11 digits
        "570001",  # a PIN code
    ],
)
def test_mobile_look_alikes_are_not_mobile(masker, not_a_mobile):
    assert kinds_found(masker, f"Number {not_a_mobile} here") == []


def test_email_is_found(masker):
    assert kinds_found(masker, "Write to asha.rao17@example.com.") == [
        ("EMAIL_ADDRESS", "asha.rao17@example.com")
    ]


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        (AADHAAR, f"XXXX XXXX {AADHAAR[-4:]}"),
        (f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}", f"XXXX XXXX {AADHAAR[-4:]}"),
        ("ABCPK1234F", "XXXXXX234F"),
        ("+919812345678", "+91XXXXXX5678"),
        ("+91 98123 45678", "+91XXXXXX5678"),
        ("9812345678", "XXXXXX5678"),
        ("asha.rao17@example.com", "a***@example.com"),
    ],
)
def test_masked_formats_keep_a_short_hint(masker, text, masked):
    assert masker.mask_text(text) == masked


def test_text_without_pii_is_unchanged(masker):
    text = "Order 1042 for Kaveri Stores, Mandya 571401: Rs 12,345.00 on 2026-12-01"
    assert masker.mask_text(text) == text


def test_mask_value_walks_rows_and_keeps_numbers(masker):
    rows = [{"id": 7, "phone": "+919812345678", "tags": ["call 9812345678"], "paid": True}]
    assert masker.mask_value(rows) == [
        {"id": 7, "phone": "+91XXXXXX5678", "tags": ["call XXXXXX5678"], "paid": True}
    ]
