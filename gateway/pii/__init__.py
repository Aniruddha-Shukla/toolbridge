"""Step 5 of the pipeline: finding and masking personal data (PII) with Microsoft Presidio.

  recognizers.py - what counts as PII: Aadhaar, PAN, Indian mobile numbers, emails
  masking.py     - the one `mask_text` / `mask_value` / `mask_rows` used everywhere
  verhoeff.py    - the Aadhaar check digit

Kept free of imports on purpose: importing gateway.pii.verhoeff (as the seed script does)
should not load Presidio.
"""
