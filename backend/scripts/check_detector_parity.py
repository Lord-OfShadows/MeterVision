"""
Check that the ONNX detector used by the backend reproduces the original
YOLOv8 .pt checkpoint (Ultralytics predict) on real photos.

    python scripts/check_detector_parity.py --pt <det_r2/best.pt> --images <dir or list file> [--n 60]

Needs `ultralytics` only for this check; the backend itself does not.
"""
import argparse, json, sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.ml.meter_reader.detector import DisplayDetector  # noqa: E402


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / u if u > 0 else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pt", required=True)
    ap.add_argument("--onnx", default=str(Path(__file__).resolve().parents[1] / "models/meter_reader_r2/detector_det_r2.onnx"))
    ap.add_argument("--images", required=True)
    ap.add_argument("--n", type=int, default=60)
    a = ap.parse_args()
    from ultralytics import YOLO
    p = Path(a.images)
    paths = sorted(p.glob("*.jpg")) if p.is_dir() else [Path(x.strip()) for x in open(p) if x.strip()]
    paths = paths[: a.n]
    ref, onnx = YOLO(a.pt), DisplayDetector(Path(a.onnx))
    ious, conf_diff, top_match = [], [], 0
    for path in paths:
        img = cv2.imread(str(path))
        r = ref.predict(img, imgsz=512, conf=0.1, device="cpu", verbose=False)[0]
        rb = sorted([(b.tolist(), float(c)) for b, c in zip(r.boxes.xyxy, r.boxes.conf)], key=lambda t: -t[1])
        ob = onnx.detect(img, conf=0.1)
        if not rb and not ob:
            top_match += 1
            continue
        if rb and ob:
            ious.append(iou(rb[0][0], ob[0][0])); conf_diff.append(abs(rb[0][1] - ob[0][1]))
            top_match += ious[-1] > 0.95
    out = {"n": len(paths), "top_box_match(IoU>0.95 or both empty)": top_match,
           "mean_iou": float(np.mean(ious)) if ious else None, "min_iou": float(np.min(ious)) if ious else None,
           "max_conf_diff": float(np.max(conf_diff)) if conf_diff else None}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
