#!/usr/bin/env python
"""
Evaluate the meter-reading pipeline (EasyOCR + digit model + fusion +
quality classifier) against LABELLED photos.

    python -m scripts.evaluate_pipeline --labels labels.csv --images-root DIR \
        [--split test] [--max-side 0] [--out report.json]

labels.csv columns (header required):
    image          path relative to --images-root
    reading        ground-truth reading exactly as on the meter (e.g. 012450)
    split          train | val | test        (evaluation uses --split only)
    category       optional: ok | blur | reflection | mismatch | irrelevant
    meter_type     optional: digital | electromechanical

Leakage controls
  * only rows of the requested split are evaluated;
  * the run aborts if the same image content (SHA-256) appears in the
    evaluated split AND in another split (near-duplicate photos are not
    detected - deduplicate by meter/visit when building the splits).

Metrics (only computed from rows that have the needed labels)
  * exact-match reading accuracy (final fused reading)
  * digit-level accuracy (aligned on the right, i.e. least significant digit)
  * per-source accuracy (coarse OCR, digit model) and model/OCR disagreement
  * confidence calibration buckets
  * share of photos that would be routed to review
      (OCR status != success, i.e. low confidence or non-ok photo)
  * latency per image (p50 / p95)
  * classification confusion matrix + per-class precision/recall
    (only when `category` labels exist)

No metric is reported for rows without ground truth. This script never
invents labels.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# The pipeline only needs settings for thresholds; provide inert values so
# the script can run without a Supabase project.
os.environ.setdefault("SUPABASE_URL", "http://unused.local")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "unused")
os.environ.setdefault("JWT_SECRET", "unused-" + "x" * 32)
os.environ.setdefault("PRELOAD_MODELS", "false")


def digits_only(text: str | None) -> str:
    return "".join(ch for ch in (text or "") if ch.isdigit())


def normalise(text: str | None) -> str | None:
    from app.ml.reading_parser import parse_reading

    parsed = parse_reading(text)
    return str(parsed.value) if parsed.is_valid else None


def digit_accuracy(pred: str | None, truth: str) -> tuple[int, int]:
    """Right-aligned digit comparison. Returns (correct, total)."""
    p, t = digits_only(pred), digits_only(truth)
    total = len(t)
    if not p:
        return 0, total
    # Leading zeros carry no value (the fused reading drops them), so pad
    # both sides with zeros before comparing digit by digit from the right.
    width = max(len(p), len(t))
    p, t = p.rjust(width, "0"), t.rjust(width, "0")
    correct = sum(1 for a, b in zip(p[-total:], t[-total:]) if a == b)
    return correct, total


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_rows(labels: Path) -> list[dict]:
    with labels.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    required = {"image", "reading", "split"}
    if not rows or not required.issubset(rows[0].keys()):
        raise SystemExit(f"labels file must have columns {sorted(required)}")
    return rows


def check_leakage(rows: list[dict], root: Path, split: str) -> None:
    hashes: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        path = root / row["image"]
        if path.exists():
            hashes[sha256(path)].add(row["split"])
    leaked = [h for h, splits in hashes.items() if split in splits and len(splits) > 1]
    if leaked:
        raise SystemExit(
            f"{len(leaked)} image(s) in split '{split}' also appear in another split - fix the splits first."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--labels", required=True, type=Path)
    parser.add_argument("--images-root", required=True, type=Path)
    parser.add_argument("--split", default="test")
    parser.add_argument("--max-side", type=int, default=None, help="override OCR_MAX_IMAGE_SIDE (0 = off)")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    if args.max_side is not None:
        os.environ["OCR_MAX_IMAGE_SIDE"] = str(args.max_side)

    from app.core.config import settings
    from app.services.ai_service import AIService, registry
    from app.services.ocr_service import decide_ocr_status

    rows = load_rows(args.labels)
    check_leakage(rows, args.images_root, args.split)
    rows = [r for r in rows if r["split"] == args.split]
    if args.limit:
        rows = rows[: args.limit]
    if not rows:
        raise SystemExit(f"no rows in split '{args.split}'")

    registry.preload()
    ai = AIService()

    exact = digit_ok = digit_total = 0
    coarse_ok = model_ok = model_seen = disagreements = comparable = 0
    routed = 0
    latencies: list[float] = []
    calibration: dict[str, list[int]] = defaultdict(list)
    decisions = Counter()
    confusion: dict[str, Counter] = defaultdict(Counter)
    meter_confusion: dict[str, Counter] = defaultdict(Counter)
    missing = 0
    per_image = []

    for row in rows:
        path = args.images_root / row["image"]
        if not path.exists():
            missing += 1
            continue
        truth = normalise(row["reading"])
        if truth is None:
            print(f"skipping {row['image']}: unparseable ground truth {row['reading']!r}", file=sys.stderr)
            continue

        started = time.perf_counter()
        result = ai.process_image(path.read_bytes())
        latencies.append((time.perf_counter() - started) * 1000)

        predicted = result.get("reading")
        status = decide_ocr_status(predicted, result.get("reading_confidence"), result.get("classification_category"))
        if status.value != "success":
            routed += 1

        hit = predicted is not None and normalise(predicted) == truth
        exact += hit
        c, t = digit_accuracy(predicted, row["reading"])
        digit_ok += c
        digit_total += t
        decisions[result.get("fusion_decision")] += 1

        conf = result.get("reading_confidence")
        if conf is not None:
            bucket = f"{min(int(conf * 10), 9) / 10:.1f}"
            calibration[bucket].append(int(hit))

        coarse = normalise(result.get("coarse_reading"))
        coarse_ok += int(coarse == truth)
        model = result.get("model_result")
        if model:
            model_seen += 1
            model_val = normalise(model.get("text"))
            model_ok += int(model_val == truth)
            if coarse is not None and model_val is not None:
                comparable += 1
                disagreements += int(model_val != coarse)

        if row.get("category"):
            confusion[row["category"]][result.get("classification_category")] += 1
        if row.get("meter_type"):
            meter_confusion[row["meter_type"]][result.get("meter_type")] += 1

        per_image.append({
            "image": row["image"], "truth": truth, "predicted": predicted,
            "confidence": conf, "status": status.value, "decision": result.get("fusion_decision"),
            "category": result.get("classification_category"), "ms": round(latencies[-1]),
        })

    n = len(per_image)
    if n == 0:
        raise SystemExit("no images could be evaluated")

    def per_class(matrix: dict[str, Counter]) -> dict:
        labels = sorted(set(matrix) | {p for c in matrix.values() for p in c if p})
        out = {}
        for label in labels:
            tp = matrix.get(label, Counter())[label]
            fn = sum(matrix.get(label, Counter()).values()) - tp
            fp = sum(matrix[t][label] for t in matrix if t != label)
            out[label] = {
                "precision": round(tp / (tp + fp), 3) if tp + fp else None,
                "recall": round(tp / (tp + fn), 3) if tp + fn else None,
                "support": tp + fn,
            }
        return out

    report = {
        "split": args.split,
        "images_evaluated": n,
        "images_missing": missing,
        "settings": {
            "OCR_MAX_IMAGE_SIDE": settings.OCR_MAX_IMAGE_SIDE,
            "OCR_LOW_CONFIDENCE": settings.OCR_LOW_CONFIDENCE,
            "DIGIT_MODEL_MIN_CONFIDENCE": settings.DIGIT_MODEL_MIN_CONFIDENCE,
            "DIGIT_MODEL_OVERRIDE_CONFIDENCE": settings.DIGIT_MODEL_OVERRIDE_CONFIDENCE,
            "BLUR_THRESHOLD": settings.BLUR_THRESHOLD,
        },
        "exact_match_accuracy": round(exact / n, 4),
        "digit_accuracy": round(digit_ok / digit_total, 4) if digit_total else None,
        "coarse_ocr_accuracy": round(coarse_ok / n, 4),
        "digit_model_accuracy": round(model_ok / model_seen, 4) if model_seen else None,
        "model_vs_ocr_disagreement_rate": round(disagreements / comparable, 4) if comparable else None,
        "routed_to_review_rate": round(routed / n, 4),
        "fusion_decisions": dict(decisions),
        "confidence_calibration": {
            b: {"n": len(v), "accuracy": round(sum(v) / len(v), 3)} for b, v in sorted(calibration.items())
        },
        "latency_ms": {
            "p50": round(statistics.median(latencies)),
            "p95": round(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)]),
            "mean": round(statistics.mean(latencies)),
        },
        "classification": (
            {"confusion": {k: dict(v) for k, v in confusion.items()}, "per_class": per_class(confusion)}
            if confusion else "not computed - no `category` labels"
        ),
        "meter_type": (
            {"confusion": {k: dict(v) for k, v in meter_confusion.items()}, "per_class": per_class(meter_confusion)}
            if meter_confusion else "not computed - no `meter_type` labels"
        ),
        "per_image": per_image,
    }

    text = json.dumps(report, indent=2, default=str)
    if args.out:
        args.out.write_text(text)
    print(text if not args.out else json.dumps({k: v for k, v in report.items() if k != "per_image"}, indent=2, default=str))


if __name__ == "__main__":
    main()
