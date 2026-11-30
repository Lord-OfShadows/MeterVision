"""
Decide the final machine reading from the three sources the pipeline has:

  coarse  - EasyOCR on the whole photo (best digit cluster)
  rescan  - EasyOCR again on a tight, upscaled, contrast-enhanced crop
  model   - the trained MultiDigitNet digit reader

Rules (prefer "no reading -> human review" over a confident wrong number):

1. Every candidate is parsed with reading_parser; invalid text is dropped.
2. OCR is *corroborated* when coarse and rescan agree (readings_agree) and
   the rescan confidence >= min_reading_confidence. Uncorroborated OCR is
   only usable when the coarse confidence alone is high (>= min + 0.15),
   which mirrors the original heuristic gate.
3. The model can only output exactly 6 digits 0-9 (no decimal point, no
   variable length). When the OCR text has a decimal point or more than 6
   integer digits, the model is NOT comparable and is ignored ("unsupported
   by model").
4. Model and OCR both usable:
     same value                      -> accept, source "model+ocr"
     differ, OCR corroborated        -> disagreement, no reading (review)
     differ, OCR not corroborated,
       model conf >= override        -> model
     otherwise                       -> disagreement, no reading (review)
5. Only one source usable -> use it (its confidence later decides whether
   the OCR status is success or low_confidence).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from app.ml.reading_parser import ParsedReading, parse_reading

MODEL_DIGITS = 6


@dataclass
class FusionResult:
    reading: str | None
    value: Decimal | None
    confidence: float | None
    source: str | None              # "model+ocr" | "trained_model" | "ocr_heuristic" | None
    decision: str                   # agreement | model_only | ocr_only | model_override | disagreement | none
    model_comparable: bool = True
    notes: list[str] = field(default_factory=list)


def _model_value(model_result: dict | None) -> ParsedReading | None:
    if not model_result:
        return None
    # raw_text keeps the leading zeros the model predicted (always 6 digits)
    return parse_reading(model_result.get("raw_text") or model_result.get("text"))


def fuse_readings(
    coarse: dict | None,
    rescan: dict | None,
    agrees: bool,
    model_result: dict | None,
    *,
    min_reading_confidence: float,
    model_min_confidence: float,
    model_override_confidence: float,
) -> FusionResult:
    notes: list[str] = []

    # ---------------- OCR candidate ----------------
    ocr_parsed: ParsedReading | None = None
    ocr_conf: float | None = None
    ocr_corroborated = False

    if coarse is not None:
        coarse_parsed = parse_reading(coarse.get("text"))
        if not coarse_parsed.is_valid:
            notes.append(f"coarse OCR text rejected: {coarse_parsed.reason}")
        else:
            if rescan is not None and agrees and rescan.get("confidence", 0) >= min_reading_confidence:
                ocr_parsed, ocr_conf, ocr_corroborated = coarse_parsed, float(rescan["confidence"]), True
            elif rescan is None and coarse.get("confidence", 0) >= min_reading_confidence + 0.15:
                ocr_parsed, ocr_conf = coarse_parsed, float(coarse["confidence"])
            elif rescan is not None and not agrees:
                notes.append("coarse and rescan OCR disagree")
            else:
                notes.append("OCR confidence too low")

    # ---------------- Model candidate ----------------
    model_parsed: ParsedReading | None = None
    model_conf: float | None = None
    model_comparable = True

    if model_result is not None:
        parsed = _model_value(model_result)
        conf = float(model_result.get("confidence") or 0.0)
        if parsed is None or not parsed.is_valid:
            notes.append("model output unparseable")
        elif conf < model_min_confidence:
            notes.append(f"model confidence {conf:.2f} below {model_min_confidence:.2f}")
        else:
            model_parsed, model_conf = parsed, conf

    if ocr_parsed is not None and (ocr_parsed.has_decimal or ocr_parsed.integer_digits > MODEL_DIGITS):
        if model_parsed is not None:
            notes.append("reading format not representable by the 6-digit model; model ignored")
        model_parsed, model_conf, model_comparable = None, None, False

    # ---------------- Decision ----------------
    if model_parsed is not None and ocr_parsed is not None:
        if model_parsed.value == ocr_parsed.value:
            return FusionResult(
                reading=str(ocr_parsed.value), value=ocr_parsed.value,
                confidence=max(model_conf or 0.0, ocr_conf or 0.0),
                source="model+ocr", decision="agreement", notes=notes,
            )
        if not ocr_corroborated and (model_conf or 0.0) >= model_override_confidence:
            notes.append("model overrides uncorroborated OCR")
            return FusionResult(
                reading=str(model_parsed.value), value=model_parsed.value,
                confidence=model_conf, source="trained_model",
                decision="model_override", notes=notes,
            )
        notes.append(
            f"model ({model_parsed.value}) and OCR ({ocr_parsed.value}) disagree"
        )
        return FusionResult(
            reading=None, value=None, confidence=None, source=None,
            decision="disagreement", notes=notes,
        )

    if model_parsed is not None:
        return FusionResult(
            reading=str(model_parsed.value), value=model_parsed.value,
            confidence=model_conf, source="trained_model",
            decision="model_only", model_comparable=model_comparable, notes=notes,
        )

    if ocr_parsed is not None:
        return FusionResult(
            reading=str(ocr_parsed.value), value=ocr_parsed.value,
            confidence=ocr_conf, source="ocr_heuristic",
            decision="ocr_only", model_comparable=model_comparable, notes=notes,
        )

    return FusionResult(
        reading=None, value=None, confidence=None, source=None,
        decision="none", model_comparable=model_comparable, notes=notes,
    )
