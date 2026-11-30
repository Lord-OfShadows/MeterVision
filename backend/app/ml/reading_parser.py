"""
Parse and normalise raw OCR / model text into a meter reading.

Meter-reading format (matches meter_readings.reading_value NUMERIC(10,2)):
    1-8 integer digits, optionally "." followed by 1-2 decimal digits.

Normalisation is deliberately conservative:
  * whitespace, thousands separators (",") and a trailing "kWh" are removed;
  * the look-alike letters O/o/D/Q -> 0 and I/l/| -> 1 are only mapped when
    the text is otherwise digits (at least 75% digits) AND at most ONE such
    substitution is needed. Anything more ambiguous is rejected instead of
    being silently turned into a possibly wrong number;
  * more than one decimal point, more than 2 decimals, letters that are not
    look-alikes, or an empty result -> invalid.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

MAX_INTEGER_DIGITS = 8
MAX_DECIMALS = 2

_LOOKALIKES = {
    "O": "0", "o": "0", "D": "0", "Q": "0",
    "I": "1", "l": "1", "|": "1",
}
_STRIP_RE = re.compile(r"[\s,]")
_UNIT_RE = re.compile(r"k\s*w\s*h$", re.IGNORECASE)
_FINAL_RE = re.compile(r"^\d{1,%d}(\.\d{1,%d})?$" % (MAX_INTEGER_DIGITS, MAX_DECIMALS))


@dataclass(frozen=True)
class ParsedReading:
    status: str                    # "valid" | "invalid" | "empty"
    value: Decimal | None = None
    text: str | None = None        # normalised text, e.g. "012450.5"
    substitutions: int = 0
    reason: str | None = None

    @property
    def is_valid(self) -> bool:
        return self.status == "valid"

    @property
    def has_decimal(self) -> bool:
        return bool(self.text and "." in self.text)

    @property
    def integer_digits(self) -> int:
        if not self.text:
            return 0
        return len(self.text.split(".")[0])


def parse_reading(raw: str | None) -> ParsedReading:
    if raw is None:
        return ParsedReading(status="empty", reason="no text")

    text = _STRIP_RE.sub("", str(raw))
    text = _UNIT_RE.sub("", text)
    if not text:
        return ParsedReading(status="empty", reason="no text")

    digit_count = sum(ch.isdigit() for ch in text)
    lookalike_count = sum(ch in _LOOKALIKES for ch in text)

    substitutions = 0
    if lookalike_count:
        if digit_count / len(text) < 0.75:
            return ParsedReading(status="invalid", reason="too many non-digit characters")
        if lookalike_count > 1:
            return ParsedReading(status="invalid", reason="ambiguous characters (more than one look-alike letter)")
        text = "".join(_LOOKALIKES.get(ch, ch) for ch in text)
        substitutions = lookalike_count

    if text.count(".") > 1:
        return ParsedReading(status="invalid", reason="more than one decimal point")

    if text.startswith("."):
        return ParsedReading(status="invalid", reason="missing integer part")

    if text.endswith("."):
        text = text[:-1]

    if not _FINAL_RE.match(text):
        return ParsedReading(status="invalid", reason="not a valid meter reading format")

    try:
        value = Decimal(text)
    except InvalidOperation:
        return ParsedReading(status="invalid", reason="not numeric")

    return ParsedReading(status="valid", value=value, text=text, substitutions=substitutions)
