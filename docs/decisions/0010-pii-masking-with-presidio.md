# 0010: PII masking with Presidio pattern recognizers, measured on 100 labelled strings

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 5

## Context

Tool results carry customers' Aadhaar, PAN, mobile numbers and emails. The build kit asks
for `gateway/pii/` using Microsoft Presidio, with custom recognizers for Aadhaar (12
digits, optionally 4-4-4, Verhoeff checksum), PAN (5 letters, 4 digits, 1 letter) and
Indian mobile numbers (optional +91, 10 digits starting 6-9); emails too. Results must be
masked before they leave the gateway, admins may see unmasked values only if
`config/policies.yaml` allows it, and precision/recall must be measured on 100 strings
including near misses.

What Presidio 2.2.366 already ships (checked in the installed source before writing
anything): `InAadhaarRecognizer` (rejects first digits 0 and 1, so it would miss every
seeded fake, ADR 0003), `InPanRecognizer` (three patterns, the weakest at score 0.01
matches almost any 10-character code with 4 digits), no Indian-mobile recognizer (the
generic `PhoneRecognizer` uses the phonenumbers library), and `EmailRecognizer` (whose
domain check downloads the public suffix list from the internet on first use).

## Options considered

1. **Presidio's defaults plus a spaCy model.** Brings name and location detection (NER),
   but needs a ~15-500 MB model download, adds tens of milliseconds per call, and would
   mask business and city names the agent needs. The built-in Aadhaar recognizer misses
   our data.
2. **Plain regular expressions, no Presidio** (what Phase 4's audit redaction did). Small,
   but the build kit asks for Presidio, and Presidio gives overlap resolution, scores and
   operators for free.
3. **Presidio with four pattern recognizers and the "no_op" NLP engine** (chosen). Our
   own Aadhaar (any first digit, Verhoeff), PAN (4th letter must be a holder type:
   P, C, H, F, A, T, B, L, J, G), Indian mobile (optional +91 with space or dash, 5-5
   spacing) and Presidio's email recognizer with the domain check made offline. No
   language model is loaded.

## Decision

Option 3.

- `gateway/pii/recognizers.py` defines what is found; `gateway/pii/masking.py` has one
  `PiiMasker` (`find`, `mask_text`, `mask_value`) used by the pipeline, the audit log, the
  approvals CLI and the eval. `verhoeff.py` moved from `demo_db/` to `gateway/pii/`.
- Masked formats keep a hint, so a person can still tell records apart:
  Aadhaar `XXXX XXXX 8901`, PAN `XXXXXX234F`, mobile `+91XXXXXX5678` / `XXXXXX5678`,
  email `a***@example.com`.
- Pipeline step 5 masks everything returned to the caller: rows, approval previews and
  error messages. Masking failure fails the call (never an unmasked fallback).
- `config/policies.yaml` has a required `unmasked_pii_roles` list, `[admin]` in the demo
  (admins approve writes and must see what they approve). The audit log is masked for
  everyone; the approvals table keeps raw values because the approved write needs them.
- Masking time per result is logged (`toolbridge.pipeline`, "pii masking for X took N ms").

Measured on `evals/pii_cases.yaml` (`uv run python -m evals.score_pii`, 100 cases, 38 with
no PII; the recognizers were written before the cases and not changed after scoring):

| type | precision | recall | test split |
|---|---|---|---|
| aadhaar | 0.952 | 1.000 | 1.000 / 1.000 |
| pan | 1.000 | 1.000 | 1.000 / 1.000 |
| mobile | 0.923 | 0.960 | 1.000 / **0.857** |
| email | 1.000 | 1.000 | 1.000 / 1.000 |

All types meet the targets (recall >= 0.95, precision >= 0.90) over all 100 cases. On the
30 held-out test cases, mobile recall is 0.857: the one miss is `09752714841`, a mobile
written with the domestic trunk prefix 0. It is reported, not fixed after the fact: the
rule is not to tune on test cases. The three wrong finds are a 10-digit courier number
and a tracking number that look exactly like mobiles, and a 12-digit UPI reference that
happens to pass the Verhoeff check (about 1 in 10 random 12-digit numbers do). Mean time
per string (find + mask) is about 0.4 ms.

## Consequences

- Names and addresses are not masked: the business needs them, and finding them needs a
  language model. Personal contact names are therefore visible to every role.
- Masking is by content, not by column name, so a mistyped value in a PII column (one the
  recognizers do not find) would pass through. Audit arguments named like PII columns are
  hidden completely as a second line of defence.
- A next version could accept the leading-0 mobile format and context words ("AWB",
  "UTR") that lower scores; both must then be re-measured on new test cases.
- Importing Presidio adds about 4 s to gateway start-up (spaCy is imported, no model is
  loaded).
