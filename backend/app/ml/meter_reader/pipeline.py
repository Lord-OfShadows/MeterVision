"""
MeterVision meter-reading inference pipeline (detector + digit reader + optional
photo classifier; which files are used is set in model_registry.json).

    from app.ml.meter_reader.pipeline import load_pipeline
    pipe = load_pipeline()                 # once per process
    result = pipe.predict_meter(image)     # bytes | PIL.Image | numpy BGR array
    result = pipe.predict_meter(image, typed="12345")   # + verify of a typed reading

or the module-level shortcut `predict_meter(image)` which uses the process-wide
pipeline (loaded on first use).

Steps: validation -> orientation/resize -> image quality -> detection ->
bbox validation -> crops (+variants) -> reader -> completeness check ->
crop quality + display type -> decision -> structured result.

The pipeline never invents a reading: when a step fails, `reading` is None
and the decision is manual.
"""

from __future__ import annotations

import io
import json
import os
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from app.ml.meter_reader import policy
from app.ml.meter_reader.quality import crop_quality, display_features, display_type, image_quality

BACKEND = Path(__file__).resolve().parents[3]
DEFAULT_DIR = BACKEND / "models" / "meter_reader"

# Crop variants used for the agreement signal: (pad, dx, dy) as fractions of the box.
VARIANTS = [(0.0, 0, 0), (0.02, 0, 0), (0.04, 0, 0), (0.075, 0, 0), (0.04, -0.05, 0), (0.04, 0.05, 0), (0.04, 0, -0.1)]


class ModelUnavailable(RuntimeError):
    """Model files are missing or failed to load. Callers must not fall back to a fake reading."""


class InvalidImage(ValueError):
    """The input is not a decodable image of acceptable size."""


@dataclass
class PipelineConfig:
    registry: dict
    model_dir: Path

    @property
    def th(self) -> dict:
        return self.registry["thresholds"]


def load_config(model_dir: Path | None = None) -> PipelineConfig:
    model_dir = Path(model_dir or os.environ.get("METER_READER_DIR") or DEFAULT_DIR)
    reg_path = model_dir / "model_registry.json"
    if not reg_path.exists():
        raise ModelUnavailable(f"model registry not found in {model_dir.name}")
    registry = json.loads(reg_path.read_text())
    override = os.environ.get("METER_READER_THRESHOLDS_JSON")   # optional runtime override
    if override:
        registry["thresholds"].update(json.loads(override))
    return PipelineConfig(registry=registry, model_dir=model_dir)


def decode_image(data: bytes, max_pixels: int) -> np.ndarray:
    if not data:
        raise InvalidImage("empty_image")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > max_pixels:
            raise InvalidImage("image_too_large")
        img = ImageOps.exif_transpose(img).convert("RGB")
    except InvalidImage:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidImage("not_an_image") from exc
    return cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / u if u > 0 else 0.0


def _crop(img: np.ndarray, box, pad=0.0, dx=0.0, dy=0.0) -> np.ndarray:
    H, W = img.shape[:2]
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    x1, x2 = x1 + dx * w - pad * w, x2 + dx * w + pad * w
    y1, y2 = y1 + dy * h - pad * h, y2 + dy * h + pad * h
    return img[max(0, int(y1)):min(H, int(y2)), max(0, int(x1)):min(W, int(x2))]


def _pil(c: np.ndarray) -> Image.Image:
    return Image.fromarray(cv2.cvtColor(c, cv2.COLOR_BGR2RGB))


def normalise_reading(text: str) -> str:
    """Leading zeros carry no value; an all-zero display reads '0'."""
    t = text.lstrip("0")
    return t if t else ("0" if text else "")


class MeterReadingPipeline:

    def __init__(self, config: PipelineConfig, detector=None, reader=None, classifier=None):
        self.config = config
        reg = config.registry
        threads = int(os.environ.get("METER_READER_THREADS", "2"))
        if detector is None or reader is None:
            from app.ml.meter_reader.detector import DisplayDetector
            from app.ml.meter_reader.reader import load_reader

            det_path = config.model_dir / reg["detector"]["file"]
            rdr_path = config.model_dir / reg["reader"]["file"]
            missing = [p.name for p in (det_path, rdr_path) if not p.exists()]
            if missing:
                raise ModelUnavailable("missing model file(s): " + ", ".join(missing))
            try:
                detector = detector or DisplayDetector(det_path, imgsz=reg["detector"]["input_size"], threads=threads)
                reader = reader or load_reader(rdr_path, threads=threads)   # .pt (torch) or .onnx
            except Exception as exc:  # noqa: BLE001
                raise ModelUnavailable(f"model load failed: {type(exc).__name__}") from exc
        # optional photo classifier: a failure here only disables the retake check
        if classifier is None and reg.get("classifier"):
            cls_path = config.model_dir / reg["classifier"]["file"]
            try:
                from app.ml.meter_reader.classifier import PhotoClassifier
                classifier = PhotoClassifier(cls_path, threads=threads)
            except Exception:  # noqa: BLE001
                classifier = None
        self.detector, self.reader, self.classifier = detector, reader, classifier
        self.model_version = reg["model_version"]
        self._lock = threading.Lock()   # torch / onnxruntime sessions are used one request at a time

    # ------------------------------------------------------------------
    def predict_meter(self, image: Any, typed: str | None = None) -> dict:
        """typed: optional reading the officer entered. When given, the result also
        holds `verify` = does the photo show that number (CTC score, not a probability)."""
        started = time.perf_counter()
        th = self.config.th
        warnings: list[str] = []
        res: dict[str, Any] = {
            "success": False, "reading": None, "decision": policy.MANUAL, "requires_confirmation": True,
            "reasons": [], "warnings": warnings, "display_detected": False, "bbox": None,
            "display_type": "unknown", "meter_type": "unknown",
            "quality": {"label": "unknown"}, "confidence": {"detector": None, "reader": None,
                                                             "variant_agreement": None, "calibrated": False},
            "detections": 0, "image": None, "model_version": self.model_version, "processing_ms": None,
            "photo_check": None, "verify": None,
        }
        # per-request value kept in res (not on self): requests may run concurrently
        res["_typed"] = normalise_reading(str(typed).split(".")[0].strip()) if typed not in (None, "") else None

        # 1. validation / decoding
        try:
            if isinstance(image, (bytes, bytearray)):
                img = decode_image(bytes(image), th["max_pixels"])
            elif isinstance(image, Image.Image):
                img = cv2.cvtColor(np.asarray(ImageOps.exif_transpose(image).convert("RGB")), cv2.COLOR_RGB2BGR)
            elif isinstance(image, np.ndarray) and image.ndim == 3 and image.shape[2] == 3:
                img = image
            else:
                raise InvalidImage("unsupported_input")
        except InvalidImage as exc:
            res["reasons"] = [str(exc)]
            return self._finish(res, started)
        H0, W0 = img.shape[:2]
        res["image"] = {"width": W0, "height": H0}
        if min(H0, W0) < th["min_side_px"]:
            res["reasons"] = ["image_too_small"]
            return self._finish(res, started)
        # match the training resolution (photos were 720x1280): long side <= max_side_px
        scale = min(1.0, th["max_side_px"] / max(H0, W0))
        if scale < 1.0:
            img = cv2.resize(img, (int(round(W0 * scale)), int(round(H0 * scale))), interpolation=cv2.INTER_AREA)

        # 2. image quality
        iq = image_quality(img)

        try:
            with self._lock:
                if self.classifier is not None:
                    try:
                        res["_classifier"] = self.classifier.classify(img)
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"classifier_error:{type(exc).__name__}")
                return self._infer(img, scale, iq, res, warnings, started)
        except Exception as exc:  # noqa: BLE001 - model/runtime failure: never fabricate
            res.update(success=False, reading=None, decision=policy.MANUAL, reasons=["inference_failed"])
            warnings.append(f"inference_error:{type(exc).__name__}")
            return self._finish(res, started)

    # ------------------------------------------------------------------
    def _infer(self, img, scale, iq, res, warnings, started) -> dict:
        th = self.config.th
        H, W = img.shape[:2]

        # 3. detection
        dets = self.detector.detect(img, conf=th["detector_min_confidence"])
        # 4. bbox validation
        valid = []
        for box, conf in dets:
            w, h = box[2] - box[0], box[3] - box[1]
            if w <= 4 or h <= 4:
                continue
            area = w * h / (W * H)
            if not (th["bbox_min_area_fraction"] <= area <= th["bbox_max_area_fraction"]):
                warnings.append("detection_rejected_size")
                continue
            if not (th["bbox_min_aspect"] <= w / h <= th["bbox_max_aspect"]):
                warnings.append("detection_rejected_aspect")
                continue
            valid.append((box, conf))
        res["detections"] = len(valid)
        if not valid:
            sig = {"display_detected": False, "image_sharpness": iq["sharpness"]}
            res["decision"], res["reasons"] = policy.decide(sig, th)
            res["quality"] = self._quality_label(iq, None)
            return self._finish(res, started)

        top_box, det_conf = valid[0]
        res["display_detected"] = True

        # 5-8. crops, variants, reader
        crops = [_crop(img, top_box, p, dx, dy) for p, dx, dy in VARIANTS]
        crops = [c for c in crops if c.size and min(c.shape[:2]) >= 8]
        if not crops:
            res["reasons"] = ["crop_failed"]
            return self._finish(res, started)
        try:
            reads = self.reader.read([_pil(c) for c in crops])
        except Exception as exc:  # noqa: BLE001
            res.update(success=False, reading=None, decision=policy.MANUAL, reasons=["reader_failed"])
            warnings.append(f"reader_error:{type(exc).__name__}")
            return self._finish(res, started)
        typed = res.get("_typed")
        if typed is not None and typed.isdigit() and hasattr(self.reader, "logits"):
            from app.ml.meter_reader.reader import verify_score
            score = verify_score(self.reader.logits([_pil(c) for c in crops]), typed)
            res["verify"] = {"typed": typed, "score": round(score, 4),
                             "accepted": score >= self.config.registry.get("verify", {}).get("accept_min", 0.1)}
        texts = [normalise_reading(t) for t, _, _ in reads]
        vote, n_vote = Counter(texts).most_common(1)[0]
        agreement = n_vote / len(texts)
        primary_conf = max(c for (t, c, _), n in zip(reads, texts) if n == vote) if vote else 0.0

        # completeness: a crop one digit-width wider on each side must read the same
        complete = True
        if vote:
            pitch = (top_box[2] - top_box[0]) / (len(vote) + 1.2)
            wide = [top_box[0] - pitch, top_box[1], top_box[2] + pitch, top_box[3]]
            wc = _crop(img, wide)
            if wc.size:
                (wt, _, _), = self.reader.read([_pil(wc)])
                complete = normalise_reading(wt) == vote

        # multiple detections: read any other confident, non-overlapping display
        conflicting = False
        for box, conf in valid[1:]:
            if conf >= th["other_display_min_confidence"] and _iou(box, top_box) < 0.3:
                warnings.append("multiple_displays_detected")
                c2 = _crop(img, box)
                if c2.size and min(c2.shape[:2]) >= 8:
                    (t2, c2conf, _), = self.reader.read([_pil(c2)])
                    t2 = normalise_reading(t2)
                    if len(t2) >= th["min_digits"] and t2 != vote and c2conf >= th["auto_min_reader_confidence"]:
                        conflicting = True
                break

        cq = crop_quality(crops[0])
        feats = display_features(img, top_box)
        dtype = display_type(feats, self.config.registry["display_type_rule"])
        if 0 < len(vote) and len(texts) - n_vote:
            warnings.append("crop_variants_disagree")

        sig = {"display_detected": True, "display_type": dtype, "detector_confidence": det_conf,
               "reader_confidence": primary_conf, "variant_agreement": agreement, "complete": complete,
               "crop_sharpness": cq["sharpness"], "image_sharpness": iq["sharpness"], "image_glare_fraction": iq["glare_fraction"],
               "conflicting_display": conflicting, "reading": vote}
        decision, reasons = policy.decide(sig, th)

        inv = 1.0 / scale
        res.update(
            success=decision != policy.MANUAL,
            reading=vote if decision != policy.MANUAL else None,
            decision=decision, reasons=reasons,
            bbox=[round(v * inv, 1) for v in top_box],
            display_type=dtype, meter_type={"lit_lcd": "lcd", "unlit_lcd": "lcd", "drum": "drum"}.get(dtype, "unknown"),
            confidence={"detector": round(det_conf, 4), "reader": round(primary_conf, 4),
                        "variant_agreement": round(agreement, 4), "complete_on_wider_crop": complete, "calibrated": False},
            quality=self._quality_label(iq, cq),
            display_features=feats,
        )
        return self._finish(res, started)

    def _quality_label(self, iq: dict, cq: dict | None) -> dict:
        th = self.config.th
        label = "clear"
        if (cq is not None and cq["sharpness"] < th["severe_blur_max_crop_sharpness"]) or iq["sharpness"] < th["severe_blur_max_image_sharpness"]:
            label = "severe_blur"
        elif cq is not None and cq["sharpness"] < th["blur_max_crop_sharpness"]:
            label = "blurry"
        elif iq["glare_fraction"] > th["glare_min_fraction"]:
            label = "glare"
        elif iq["brightness"] < th["dark_max_brightness"]:
            label = "dark"
        q = {"label": label, "image_sharpness": iq["sharpness"], "image_brightness": iq["brightness"],
             "glare_fraction": iq["glare_fraction"]}
        if cq is not None:
            q.update(display_sharpness=cq["sharpness"], display_contrast=cq["contrast"])
        return q

    def _finish(self, res: dict, started: float) -> dict:
        cls = res.pop("_classifier", None)
        if self.classifier is not None and res.get("image") is not None:
            from app.ml.meter_reader.classifier import photo_check
            res["photo_check"] = photo_check(cls, res["display_detected"], self.config.registry.get("gate", {}))
            if cls is not None:
                res["photo_check"]["classifier"] = cls   # raw numbers: logs / ocr raw_output only, not for officers
        typed = res.pop("_typed", None)
        if typed is not None and res.get("verify") is None:
            res["verify"] = {"typed": typed, "score": 0.0, "accepted": False}
        res["requires_confirmation"] = True   # never auto-submit
        res["processing_ms"] = int((time.perf_counter() - started) * 1000)
        return res


# ----------------------------------------------------------------------
_PIPELINE: MeterReadingPipeline | None = None
_LOAD_LOCK = threading.Lock()


def load_pipeline(model_dir: Path | None = None) -> MeterReadingPipeline:
    """Process-wide pipeline. Raises ModelUnavailable (never returns a dummy)."""
    global _PIPELINE
    if _PIPELINE is None:
        with _LOAD_LOCK:
            if _PIPELINE is None:
                _PIPELINE = MeterReadingPipeline(load_config(model_dir))
    return _PIPELINE


def predict_meter(image: Any) -> dict:
    return load_pipeline().predict_meter(image)
