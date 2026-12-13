"""Verhoeff check digit, the checksum used as the last digit of an Aadhaar number.

Called by gateway.pii.recognizers (the Aadhaar recognizer accepts a 12-digit number only
if its check digit is right) and by demo_db.seed.make_aadhaar() (so fake Aadhaar values
pass that check). Tested in tests/gateway/pii/test_verhoeff.py. Moved here from demo_db/
in Phase 5, so the gateway does not depend on the demo database's code.

The algorithm uses three fixed tables (from the published Verhoeff scheme):
  MULTIPLY  - multiplication in the dihedral group D5
  PERMUTE   - a permutation applied to each digit, depending on its position
  INVERSE   - the inverse of each element, used to pick the check digit
It catches every single-digit typo and every swap of two neighbouring digits.
"""

MULTIPLY = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]

PERMUTE = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]

INVERSE = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def _checksum(digits: str, offset: int) -> int:
    """Run the Verhoeff steps over the digits, right to left.

    `offset` is 1 when computing a check digit that will be appended (so every existing
    digit moves one position left), and 0 when validating a number that already has it.
    """
    state = 0
    for position, char in enumerate(reversed(digits)):
        state = MULTIPLY[state][PERMUTE[(position + offset) % 8][int(char)]]
    return state


def check_digit(digits: str) -> str:
    """Return the Verhoeff check digit to append to `digits`, e.g. "236" -> "3"."""
    if not digits.isdigit():
        raise ValueError(f"Expected only digits, got {digits!r}")
    return str(INVERSE[_checksum(digits, offset=1)])


def is_valid(number: str) -> bool:
    """True if the last digit of `number` is the correct Verhoeff check digit."""
    return number.isdigit() and _checksum(number, offset=0) == 0
