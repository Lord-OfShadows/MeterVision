"""
Photo classifier (madhav_model classifier.onnx) and the retake check.

  classifier.onnx   frozen MobileNetV3-Small + 5 photo-quality features, logistic heads
    inputs   image   (B, 3, 224, 224)  letterboxed (pad 114), RGB, ImageNet-normalised
             quality (B, 5)            log Laplacian variance, brightness, share of
                                       blown-out pixels (glare), 2-98 % contrast, edge density
    outputs  meter_type  (B, 3)  digital | electromechanical | no_meter
             readability (B, 2)  [readable, unreadable]

Preprocessing is copied from madhav_model src/mv/meter_ai.py and must stay
byte-for-byte the same, or the classifier silently degrades.

The retake check (photo_check) is ADVICE for the officer, never a block:
the app shows the message, the officer can retake or carry on.
Probabilities are not calibrated and are not shown to officers.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

TYPES = ["digital", "electromechanical", "no_meter"]

RETAKE_MESSAGES = {
    "no_meter": "No meter visible. Point the camera at the meter's display.",
    "too_dark": "Too dark. Turn on the flash or a torch.",
    "glare": "Glare on the glass. Tilt the phone slightly to avoid the reflection.",
    "blur": "Photo is blurred. Hold the phone steady and tap to focus.",
    "display_not_found": "Reading window not found. Move closer so the digits fill the frame.",
    "unreadable": "Digits are not readable. Move closer and retake.",
}


def quality_feats(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    s = 512 / max(h, w)
    g = cv2.cvtColor(cv2.resize(img, (round(w * s), round(h * s))), cv2.COLOR_BGR2GRAY)
    lap = cv2.Laplacian(g, cv2.CV_64F).var()
    p2, p98 = np.percentile(g, [2, 98])
    return np.array([np.log1p(lap), g.mean() / 255, (g >= 250).mean(), (p98 - p2) / 255,
                     cv2.Canny(g, 60, 160).mean() / 255], np.float32)


def cls_input(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    s = 224 / max(h, w)
    r = cv2.resize(img, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
    c = np.full((224, 224, 3), 114, np.uint8)
    y0, x0 = (224 - r.shape[0]) // 2, (224 - r.shape[1]) // 2
    c[y0:y0 + r.shape[0], x0:x0 + r.shape[1]] = r
    x = (cv2.cvtColor(c, cv2.COLOR_BGR2RGB).astype(np.float32) / 255 - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    return x.transpose(2, 0, 1).astype(np.float32)


class PhotoClassifier:
    def __init__(self, path: Path, threads: int = 2):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        opts.log_severity_level = 3
        self.sess = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])

    def classify(self, img_bgr: np.ndarray) -> dict:
        q = quality_feats(img_bgr)
        mt, rd = self.sess.run(None, {"image": cls_input(img_bgr)[None], "quality": q[None]})
        return {
            "meter_type": TYPES[int(mt[0].argmax())],
            "meter_type_probs": {k: round(float(v), 4) for k, v in zip(TYPES, mt[0])},
            "readable_prob": round(float(rd[0][0]), 4),
            "sharpness": round(float(np.expm1(q[0])), 2),
            "brightness": round(float(q[1] * 255), 2),
            "glare": round(float(q[2]), 5),
        }


def photo_check(cls: dict | None, display_found: bool, gate: dict) -> dict:
    """Retake advice. gate = registry["gate"] thresholds."""
    if cls is None:
        return {"retake": False, "reasons": [], "message": None, "meter_type": "unknown", "readable": None}
    reasons = []
    if cls["meter_type"] == "no_meter":
        reasons.append("no_meter")
    if cls["brightness"] < gate["min_brightness"]:
        reasons.append("too_dark")
    if cls["glare"] > gate["max_glare"]:
        reasons.append("glare")
    if cls["sharpness"] < gate["min_sharpness"]:
        reasons.append("blur")
    if gate.get("need_display", True) and not display_found:
        reasons.append("display_not_found")
    readable = cls["readable_prob"] >= gate["readable_prob_min"]
    if not readable and not reasons:
        reasons.append("unreadable")
    return {"retake": bool(reasons), "reasons": reasons,
            "message": RETAKE_MESSAGES[reasons[0]] if reasons else None,
            "meter_type": cls["meter_type"], "readable": readable}
