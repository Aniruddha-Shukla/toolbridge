"""What counts as personal data: Presidio recognizers for the four kinds the gateway masks.

Called by gateway.pii.masking, which builds Presidio's AnalyzerEngine from these.
Why custom ones (ADR 0010): Presidio 2.2.366 ships India recognizers, but its Aadhaar
recognizer rejects numbers starting with 0 or 1 (all of our fake ones, by design, ADR 0003)
and it has no Indian-mobile recognizer. Emails use Presidio's own recognizer.

All four are pattern recognizers: a regular expression finds candidates, and for Aadhaar
a checksum then rejects most false ones. None needs a language model, so the analyzer
runs with Presidio's "no_op" NLP engine.
"""

import tldextract
from presidio_analyzer import Pattern, PatternRecognizer
from presidio_analyzer.predefined_recognizers import EmailRecognizer

from gateway.pii import verhoeff

AADHAAR = "IN_AADHAAR"
PAN = "IN_PAN"
MOBILE = "IN_MOBILE"
EMAIL = "EMAIL_ADDRESS"
ENTITIES = [AADHAAR, PAN, MOBILE, EMAIL]


class AadhaarRecognizer(PatternRecognizer):
    """12 digits, written together or as 4-4-4 with spaces or dashes, whose last digit is
    the Verhoeff check digit of the first 11.

    Unlike Presidio's built-in recognizer, any first digit is accepted: real Aadhaar
    numbers start with 2-9, our seeded fakes with 0 or 1, and both must be masked.
    The checksum keeps order numbers and other 12-digit IDs out: only about 1 in 10
    random 12-digit numbers passes it.
    """

    PATTERNS = [
        # (?<![\d+]) and (?!\d): not part of a longer number, and not "+91..." (a phone).
        Pattern("aadhaar", r"(?<![\d+])\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)", 0.5),
    ]

    def __init__(self):
        super().__init__(supported_entity=AADHAAR, patterns=self.PATTERNS, name="Aadhaar")

    def validate_result(self, pattern_text: str) -> bool:
        digits = pattern_text.replace(" ", "").replace("-", "")
        return verhoeff.is_valid(digits)


class PanRecognizer(PatternRecognizer):
    """PAN: 5 letters, 4 digits, 1 letter. The 4th letter is the holder type (P person,
    C company, H family, F firm, A association, T trust, B body, L local authority,
    J artificial person, G government), which rules out many random 10-character codes.
    There is no public checksum, so the score stays below 1."""

    PATTERNS = [Pattern("pan", r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b", 0.85)]

    def __init__(self):
        super().__init__(supported_entity=PAN, patterns=self.PATTERNS, name="PAN")


class IndianMobileRecognizer(PatternRecognizer):
    """Indian mobile number: optional +91 (with an optional space or dash), then 10 digits
    starting with 6-9, optionally written 5-5 with a space or dash."""

    PATTERNS = [
        Pattern(
            "indian mobile",
            # (?<![\w+]): not glued to a word or number; (?!\d): not followed by more digits.
            r"(?<![\w+])(?:\+91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)",
            0.7,
        )
    ]

    def __init__(self):
        super().__init__(supported_entity=MOBILE, patterns=self.PATTERNS, name="IndianMobile")


# Presidio's email recognizer checks the domain with tldextract, which by default
# downloads the public suffix list from the internet the first time. An offline
# extractor uses the list bundled with tldextract instead: no network calls at runtime.
OFFLINE_TLD_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


class OfflineEmailRecognizer(EmailRecognizer):
    """Presidio's built-in email pattern, with the domain check done offline."""

    def validate_result(self, pattern_text: str) -> bool:
        return OFFLINE_TLD_EXTRACT(pattern_text).fqdn != ""


def all_recognizers() -> list[PatternRecognizer]:
    return [
        AadhaarRecognizer(),
        PanRecognizer(),
        IndianMobileRecognizer(),
        OfflineEmailRecognizer(),
    ]
