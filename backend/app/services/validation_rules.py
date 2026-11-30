"""
Pure rules for automated meter-reading validation and anomaly detection.
No database access here - everything is unit-testable.

Thresholds come from settings (see .env.example). None of them has been
calibrated against labelled PSPCL data yet; treat them as documented
starting points.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

# Reading validation outcomes (ocr_results.validation_status)
MATCH = "match"
MISMATCH = "mismatch"
INCONCLUSIVE = "inconclusive"
UNSUPPORTED = "unsupported"

# Anomaly types written to anomalies.anomaly_type
ANOMALY_READING_MISMATCH = "reading_mismatch"
ANOMALY_NEGATIVE_CONSUMPTION = "negative_consumption"
ANOMALY_HIGH_CONSUMPTION = "high_consumption"
ANOMALY_IMAGE_QUALITY = "image_quality"
ANOMALY_METER_NUMBER_MISMATCH = "meter_number_mismatch"

BAD_QUALITY_CATEGORIES = {"blur", "reflection", "irrelevant"}


@dataclass(frozen=True)
class ValidationOutcome:
    status: str
    difference: Decimal | None = None
    reason: str = ""


def compare_with_officer(
    ocr_value: Decimal | None,
    ocr_usable: bool,
    officer_value: Decimal | float | None,
    tolerance: float,
    unsupported_format: bool = False,
) -> ValidationOutcome:
    """
    Compare the machine reading with what the officer typed.

    ocr_usable must only be True when OCR status is "success" (confident AND
    the image classified ok). Uncertain OCR never marks a reading wrong: it
    yields INCONCLUSIVE and the reading follows the normal manual review.
    """
    if officer_value is None:
        return ValidationOutcome(INCONCLUSIVE, reason="no officer reading")
    if not ocr_usable or ocr_value is None:
        if unsupported_format:
            return ValidationOutcome(UNSUPPORTED, reason="reading format not supported by the pipeline")
        return ValidationOutcome(INCONCLUSIVE, reason="OCR not confident enough to validate")

    officer = Decimal(str(officer_value))
    diff = abs(ocr_value - officer)
    if diff <= Decimal(str(tolerance)):
        return ValidationOutcome(MATCH, difference=diff, reason="OCR agrees with officer reading")
    return ValidationOutcome(
        MISMATCH,
        difference=diff,
        reason=f"OCR read {ocr_value} but officer entered {officer} (difference {diff})",
    )


@dataclass(frozen=True)
class AnomalyFinding:
    anomaly_type: str
    severity: str           # low | medium | high
    reason: str
    details: dict = field(default_factory=dict)


def detect_consumption_anomalies(
    reading_value: float,
    previous_value: float | None,
    history_units: list[float],
    multiplier: float,
    min_history: int,
) -> list[AnomalyFinding]:
    """
    previous_value  - last APPROVED reading (or the consumer master baseline)
    history_units   - units_consumed of recent approved readings (newest first)
    """
    findings: list[AnomalyFinding] = []
    if previous_value is None:
        return findings

    units = reading_value - previous_value
    if units < 0:
        findings.append(
            AnomalyFinding(
                ANOMALY_NEGATIVE_CONSUMPTION,
                "high",
                f"Reading {reading_value} is lower than the previous reading {previous_value}.",
                {"reading": reading_value, "previous": previous_value},
            )
        )
        return findings

    usable = [u for u in history_units if u is not None and u > 0]
    if len(usable) < min_history:
        # Not enough history for a meaningful baseline - do not guess.
        return findings

    average = sum(usable) / len(usable)
    if units > multiplier * average:
        findings.append(
            AnomalyFinding(
                ANOMALY_HIGH_CONSUMPTION,
                "medium",
                f"Consumption {units:.2f} is more than {multiplier}x the recent average {average:.2f}.",
                {"units": units, "average": round(average, 2), "multiplier": multiplier, "history": len(usable)},
            )
        )
    return findings


def image_quality_finding(category: str | None, reasons: list[str] | None) -> AnomalyFinding | None:
    if category in BAD_QUALITY_CATEGORIES:
        return AnomalyFinding(
            ANOMALY_IMAGE_QUALITY,
            "low",
            f"Meter photo classified as '{category}'; the reading cannot be verified from the image.",
            {"category": category, "reasons": reasons or []},
        )
    return None


def mismatch_finding(outcome: ValidationOutcome, ocr_reading: str | None, officer_value) -> AnomalyFinding | None:
    if outcome.status != MISMATCH:
        return None
    return AnomalyFinding(
        ANOMALY_READING_MISMATCH,
        "high",
        outcome.reason,
        {"ocr_reading": ocr_reading, "officer_reading": float(officer_value), "difference": float(outcome.difference or 0)},
    )


# ---------------------------------------------------------------------
# Meter-number check
# ---------------------------------------------------------------------

def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def check_meter_number(
    extracted: str | None,
    extracted_confidence: float | None,
    expected: str | None,
    min_confidence: float = 0.80,
    min_digits: int = 5,
) -> str:
    """
    Returns "match" | "mismatch" | "not_found" | "inconclusive".

    Only digits are compared (OCR on nameplates rarely gets prefixes like
    "MTR-" right). A mismatch is only reported when the extracted serial is
    confident and long enough AND neither digit string contains the other;
    anything weaker is "inconclusive". Absence of a serial is never a
    mismatch.
    """
    if not extracted:
        return "not_found"
    got, want = _digits(extracted), _digits(expected)
    if not want or len(got) < min_digits or len(want) < min_digits:
        return "inconclusive"
    if got == want or got.endswith(want) or want.endswith(got) or want in got or got in want:
        return "match"
    if (extracted_confidence or 0.0) < min_confidence:
        return "inconclusive"
    return "mismatch"


def meter_number_finding(check: str, extracted: str | None) -> AnomalyFinding | None:
    if check != "mismatch":
        return None
    return AnomalyFinding(
        ANOMALY_METER_NUMBER_MISMATCH,
        "medium",
        "Serial number read from the photo does not match the consumer's registered meter.",
        # Only the extracted value is stored; the registered number is on the consumer row.
        {"extracted_serial": extracted},
    )
