"""
Image / crop quality measures and the display-type rule.

None of these numbers are calibrated probabilities. Thresholds live in the
model registry (models/meter_reader/model_registry.json) and are explained
in docs/ML_METER_READER.md together with how they were chosen.
"""

from __future__ import annotations

import cv2
import numpy as np


def image_quality(img_bgr: np.ndarray) -> dict:
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    return {
        "sharpness": round(float(cv2.Laplacian(g, cv2.CV_64F).var()), 1),
        "brightness": round(float(g.mean()), 1),
        "glare_fraction": round(float((g >= 250).mean()), 4),
    }


def crop_quality(crop_bgr: np.ndarray) -> dict:
    """Sharpness is measured at a fixed crop height (96 px) so it does not depend on photo resolution."""
    if crop_bgr.size == 0:
        return {"sharpness": 0.0, "contrast": 0.0}
    h, w = crop_bgr.shape[:2]
    g = cv2.cvtColor(cv2.resize(crop_bgr, (max(8, int(w * 96 / max(h, 1))), 96)), cv2.COLOR_BGR2GRAY)
    p2, p98 = np.percentile(g, [2, 98])
    return {"sharpness": round(float(cv2.Laplacian(g, cv2.CV_64F).var()), 1), "contrast": round(float(p98 - p2), 1)}


def display_features(img_bgr: np.ndarray, box) -> dict:
    """Backlight colour fraction and polarity on the centre of the detected region.
    polarity ~ (median - p2) / (p98 - p2): high = light panel with dark segments (LCD),
    low = dark window with light digits (drum counter)."""
    x1, y1, x2, y2 = (int(v) for v in box)
    w, h = x2 - x1, y2 - y1
    c = img_bgr[y1 + h // 5:max(y1 + h // 5 + 1, y2 - h // 5), x1 + w // 10:max(x1 + w // 10 + 1, x2 - w // 10)]
    if c.size == 0:
        return {"backlight_fraction": 0.0, "polarity": 0.5}
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    lit = float(((H >= 25) & (H <= 130) & (S >= 70) & (V >= 90)).mean())
    g = cv2.cvtColor(c, cv2.COLOR_BGR2GRAY).astype(np.float32)
    p2, p98 = np.percentile(g, [2, 98])
    pol = float((np.median(g) - p2) / max(p98 - p2, 1.0))
    return {"backlight_fraction": round(lit, 3), "polarity": round(pol, 3)}


def display_type(features: dict, rule: dict) -> str:
    if features["backlight_fraction"] >= rule["lit_lcd_min_backlight_fraction"]:
        return "lit_lcd"
    if features["polarity"] < rule["drum_max_polarity"]:
        return "drum"
    return "unlit_lcd"
