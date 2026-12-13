"""Masks personal data in text and in tool results, keeping a short hint for humans.

Called by gateway.pipeline (results and approval previews, before they leave the
gateway), gateway.audit (arguments and error text before they are stored), the approvals
CLI (`list`/`show`) and evals/score_pii.py. Built once in gateway.wiring.

Masked formats (ADR 0010). The hint is what a person needs to tell records apart or to
confirm "is this the right customer?", never enough to use the value:

    Aadhaar  0123 4567 8901       -> XXXX XXXX 8901      last 4 digits (UIDAI's own style)
    PAN      ABCPK1234F           -> XXXXXX234F          last 4 characters
    mobile   +919812345678        -> +91XXXXXX5678       country code and last 4 digits
    email    asha.rao17@example.com -> a***@example.com  first letter and the domain

Only strings are scanned. Numbers stay as they are: an id or an amount is not PII, and
the database stores phone and Aadhaar values as text.
"""

from presidio_analyzer import AnalyzerEngine, RecognizerRegistry, RecognizerResult
from presidio_analyzer.nlp_engine import NoOpNlpEngine
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

from gateway.pii.recognizers import AADHAAR, EMAIL, ENTITIES, MOBILE, PAN, all_recognizers


def mask_aadhaar(value: str) -> str:
    return "XXXX XXXX " + digits_of(value)[-4:]


def mask_pan(value: str) -> str:
    return "XXXXXX" + value[-4:]


def mask_mobile(value: str) -> str:
    prefix = "+91" if value.startswith("+91") else ""
    return prefix + "XXXXXX" + digits_of(value)[-4:]


def mask_email(value: str) -> str:
    local_part, _, domain = value.partition("@")
    return local_part[:1] + "***@" + domain


def digits_of(value: str) -> str:
    return "".join(character for character in value if character.isdigit())


MASKERS = {AADHAAR: mask_aadhaar, PAN: mask_pan, MOBILE: mask_mobile, EMAIL: mask_email}


class PiiMasker:
    def __init__(self):
        # The "no_op" NLP engine loads no language model: all four recognizers are
        # patterns (+ checksum), so tokens and named entities are not needed.
        nlp_engine = NoOpNlpEngine(models=[{"lang_code": "en", "model_name": "no_op"}])
        registry = RecognizerRegistry(recognizers=all_recognizers(), supported_languages=["en"])
        self.analyzer = AnalyzerEngine(
            registry=registry, nlp_engine=nlp_engine, supported_languages=["en"]
        )
        self.anonymizer = AnonymizerEngine()
        # Presidio's "custom" operator calls our function with the matched text.
        self.operators = {
            entity: OperatorConfig("custom", {"lambda": mask}) for entity, mask in MASKERS.items()
        }

    def find(self, text: str) -> list[RecognizerResult]:
        """Every PII value found in `text` (used by the masking and by the eval script)."""
        return self.analyzer.analyze(text=text, entities=ENTITIES, language="en")

    def mask_text(self, text: str) -> str:
        found = self.find(text)
        if not found:
            return text
        return self.anonymizer.anonymize(text, found, operators=self.operators).text

    def mask_value(self, value):
        """Mask every string inside a value: dicts and lists are walked, other types kept."""
        if isinstance(value, str):
            return self.mask_text(value)
        if isinstance(value, dict):
            return {key: self.mask_value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.mask_value(item) for item in value]
        return value
