"""
Decision policy: turn model signals into one of three decisions.

  auto_suggest               the reading is PRE-FILLED for the officer, who must still confirm it
  needs_confirmation         a candidate reading is shown, flagged, and must be checked against the meter
  manual                     no reading is suggested; the officer types it

No decision ever submits a reading. `requires_confirmation` is always True.
Thresholds come from the model registry and are NOT calibrated probabilities.
"""

from __future__ import annotations

AUTO_SUGGEST = "auto_suggest"
NEEDS_CONFIRMATION = "needs_confirmation"
MANUAL = "manual"


def decide(sig: dict, th: dict) -> tuple[str, list[str]]:
    """sig: signals from the pipeline. Returns (decision, reasons)."""
    manual, confirm = [], []

    # ---- hard stops: no reading is suggested
    if sig.get("failure"):
        manual.append(sig["failure"])
    if not sig.get("display_detected"):
        manual.append("no_display_detected")
    if sig.get("display_type") == "drum":
        manual.append("drum_counter_not_supported")
    if (sig.get("crop_sharpness") is not None and sig["crop_sharpness"] < th["severe_blur_max_crop_sharpness"]) or \
            (sig.get("image_sharpness") is not None and sig["image_sharpness"] < th["severe_blur_max_image_sharpness"]):
        manual.append("severe_blur")
    reading = sig.get("reading") or ""
    if sig.get("display_detected") and not (th["min_digits"] <= len(reading) <= th["max_digits"]):
        manual.append("unreadable_display")
    if manual:
        return MANUAL, manual

    # ---- reasons that keep a candidate in needs_confirmation
    if sig["display_type"] != "lit_lcd":
        confirm.append(f"display_type_{sig['display_type']}")
    if sig["detector_confidence"] < th["auto_min_detector_confidence"]:
        confirm.append("low_detector_confidence")
    if sig["reader_confidence"] < th["auto_min_reader_confidence"]:
        confirm.append("low_reader_confidence")
    if sig["variant_agreement"] < th["auto_min_variant_agreement"]:
        confirm.append("crop_variants_disagree")
    if not sig["complete"]:
        confirm.append("possible_partial_reading")
    if sig["crop_sharpness"] < th["blur_max_crop_sharpness"]:
        confirm.append("blurry_display")
    if sig["image_glare_fraction"] > th["glare_min_fraction"]:
        confirm.append("glare")
    if sig.get("conflicting_display"):
        confirm.append("multiple_displays_disagree")
    if not (th["auto_min_digits"] <= len(reading) <= th["auto_max_digits"]):
        confirm.append("unusual_reading_length")
    return (NEEDS_CONFIRMATION, confirm) if confirm else (AUTO_SUGGEST, [])
