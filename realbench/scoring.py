"""Versioned checks for fixture-backed results."""

from datetime import date
from decimal import Decimal
import re
import unicodedata


SCORING_VERSION = "deterministic-v2"
LEGACY_SCORING = "legacy-v1"
ANSWER_FORMATS = {
    "count": "a whole number of units",
    "eur": "a numeric amount in EUR",
    "percent": "a percentage in percentage points, e.g. 3 for 3%",
    "date": "a calendar date in YYYY-MM-DD format",
    "id": "an exact record identifier",
    "text": "a short answer, such as a named role",
}
NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|[0-9]+,[0-9]{1,2})"
NUMERIC_FORMS = {
    "count": rf"({NUMBER})(?:\s*units?)?",
    "eur": rf"(?:eur\s*|€\s*)?({NUMBER})(?:\s*(?:eur|€))?",
    "percent": rf"({NUMBER})(?:\s*(?:%|percent|per cent))?",
}


def normalize_text(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def matches_value(actual, case):
    if type(actual) not in (str, int, float):
        return False

    kind = case.answer_kind
    value = normalize_text(str(actual))
    if kind in NUMERIC_FORMS:
        match = re.fullmatch(NUMERIC_FORMS[kind], value)
        return bool(match) and Decimal(match[1].replace(",", ".")) == Decimal(case.value)
    if kind == "date":
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return False
        try:
            return date.fromisoformat(value) == date.fromisoformat(case.value)
        except ValueError:
            return False
    return value in {normalize_text(text) for text in (case.value, *case.accepted_values)}
