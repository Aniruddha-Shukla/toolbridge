# 0003: How fake PII values are generated

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 1

## Context

The demo database must contain personal data (phone numbers, emails, PAN, Aadhaar) so that
Phase 5 can show masking working. CLAUDE.md forbids real personal data. A random value in
the right format can still belong to a real person by chance; this was open question Q1.
Faker `en_IN` also does not produce one consistent format for these fields (its phone numbers
come in several styles, and it has no PAN or Aadhaar provider), and some of its surnames
contain apostrophes.

## Options considered

1. **Use Faker's values directly.** Least code, but the formats vary, so they cannot be
   checked by one regex each, and there is no PAN/Aadhaar.
2. **Our own generators producing fully valid-looking values** (Aadhaar starting 2-9 with a
   correct Verhoeff checksum). Most realistic for a checksum-based recognizer, but a value
   could match a real person's Aadhaar.
3. **Our own generators producing values that can never be real, without a valid checksum**
   (Q1 option (a) as first written). Safe, but Phase 5's Aadhaar recognizer checks the
   Verhoeff digit, so it would not detect our values and masking could not be demonstrated
   on the seeded data.
4. **Values that can never be real *and* carry a correct Verhoeff check digit.** Aadhaar
   starts with 0 or 1 (never issued) and ends in the right check digit.

## Decision

Option 4, as the project's Phase 1 build-kit prompt asks: it keeps Q1's "can never be
real" guarantee and also lets the Phase 5 checksum-based recognizer find every seeded
Aadhaar. Small functions in `demo_db/seed.py` (Verhoeff in `demo_db/verhoeff.py`), each
tested against its regex 2,000 times:

| Field | Format (regex) | Why it cannot be real |
|---|---|---|
| Aadhaar | `^[01][0-9]{11}$`, last digit = Verhoeff check digit of the first 11 | UIDAI never issues numbers starting with 0 or 1. A CHECK constraint enforces the leading digit, so the table refuses a possibly-real Aadhaar. |
| Email | `^[a-z0-9.]+@example\.com$` | `example.com` is reserved (RFC 2606). Also a CHECK constraint. |
| PAN | `^[A-Z]{5}[0-9]{4}[A-Z]$` | Not guaranteed (see below). Uses the real layout: 4th letter `P` (person), 5th letter = first letter of the surname. |
| Phone | `^\+91[6-9][0-9]{9}$` | Not guaranteed (see below). |

All values come from a fixed random seed, so every run produces the same data.

## Consequences

- Aadhaar and email values are safe by construction, and the database enforces both rules.
- Every seeded Aadhaar passes the Verhoeff check (tested for every customer row), so a
  checksum-based recognizer detects it. The recognizer must not reject a leading 0 or 1,
  or it will miss all of our values: Phase 5 has to check this.
- `demo_db/verhoeff.py` is tested against published examples (236 -> 3, 12345 -> 1) and
  for catching every single-digit typo and neighbour swap. Phase 5 can reuse it.
- The database checks only the leading digit and length, not the check digit (a CHECK
  constraint calling the algorithm would need a SQL function; not worth it for seeded data).
- **PAN and phone are only "random"**: India has no reserved fake range for mobile numbers,
  and the PAN check letter algorithm is not public. A generated value could match a real
  one by chance, but it is never linked to that person's real name or other details. If this
  matters, a later ADR can switch PAN to a pattern that is never issued.
- Postal PIN codes are real town codes (public, not personal data); street addresses are
  Faker's.
