"""Unit tests for gateway.pii.verhoeff, the Aadhaar check-digit function. No database needed."""

import random

import pytest

from gateway.pii import verhoeff


@pytest.mark.parametrize(
    ("digits", "expected"),
    [
        ("236", "3"),  # the standard worked example of the algorithm
        ("12345", "1"),
        ("0", "4"),
    ],
)
def test_check_digit_of_known_examples(digits, expected):
    assert verhoeff.check_digit(digits) == expected


def test_number_with_its_check_digit_is_valid():
    assert verhoeff.is_valid("2363")
    assert verhoeff.is_valid("123451")


def test_wrong_check_digit_is_invalid():
    assert not verhoeff.is_valid("2364")
    assert not verhoeff.is_valid("123452")


def test_every_single_digit_typo_is_caught():
    number = "1234567890" + verhoeff.check_digit("1234567890")
    for position in range(len(number)):
        for replacement in "0123456789":
            if replacement == number[position]:
                continue
            typo = number[:position] + replacement + number[position + 1 :]
            assert not verhoeff.is_valid(typo), typo


def test_every_swap_of_neighbouring_digits_is_caught():
    rng = random.Random(0)
    for _ in range(200):
        body = "".join(rng.choice("0123456789") for _ in range(11))
        number = body + verhoeff.check_digit(body)
        for i in range(len(number) - 1):
            if number[i] == number[i + 1]:
                continue
            swapped = number[:i] + number[i + 1] + number[i] + number[i + 2 :]
            assert not verhoeff.is_valid(swapped), swapped


def test_non_digits_are_rejected():
    assert not verhoeff.is_valid("12a4")
    assert not verhoeff.is_valid("")
    with pytest.raises(ValueError):
        verhoeff.check_digit("12-3")
