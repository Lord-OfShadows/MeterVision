"""
Reading-region detector: YOLOv8n (single class) exported to ONNX, run with
onnxruntime. Pre/post-processing reproduce Ultralytics' predict():
rectangular letterbox (long side 512, short side padded to a multiple of 32 with grey 114), RGB, /255, then confidence filter,
class-agnostic NMS (IoU 0.7) and mapping back to original pixels.
Parity with the original .pt checkpoint is checked by
scripts/check_detector_parity.py (see docs/ML_METER_READER.md).
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def letterbox(img_bgr: np.ndarray, size: int, stride: int = 32):
    """Ultralytics 'rect' letterbox (what .pt predict uses): scale long side to `size`,
    pad the short side only up to the next multiple of `stride`."""
    h, w = img_bgr.shape[:2]
    r = min(size / h, size / w)
    nw, nh = int(round(w * r)), int(round(h * r))
    dw, dh = ((size - nw) % stride) / 2, ((size - nh) % stride) / 2
    if (w, h) != (nw, nh):
        img_bgr = cv2.resize(img_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    out = cv2.copyMakeBorder(img_bgr, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114))
    return out, r, (left, top)


def nms(boxes: np.ndarray, scores: np.ndarray, iou_thr: float) -> list[int]:
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        if order.size == 1:
            break
        xx1 = np.maximum(boxes[i, 0], boxes[order[1:], 0])
        yy1 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        xx2 = np.minimum(boxes[i, 2], boxes[order[1:], 2])
        yy2 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        area = lambda b: (b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])
        iou = inter / (area(boxes[i]) + area(boxes[order[1:]]) - inter + 1e-9)
        order = order[1:][iou <= iou_thr]
    return keep


class DisplayDetector:
    def __init__(self, onnx_path: Path, imgsz: int = 512, threads: int = 2):
        import onnxruntime as ort  # lazy

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        self.session = ort.InferenceSession(str(onnx_path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        self.imgsz = imgsz

    def detect(self, img_bgr: np.ndarray, conf: float = 0.1, iou: float = 0.7, max_det: int = 10):
        """Returns [([x1, y1, x2, y2], confidence), ...] sorted by confidence, in original pixels."""
        lb, r, (left, top) = letterbox(img_bgr, self.imgsz)
        x = cv2.cvtColor(lb, cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        pred = self.session.run(None, {self.input_name: x})[0][0]   # (5, N): cx, cy, w, h, score
        scores = pred[4]
        m = scores >= conf
        if not m.any():
            return []
        cx, cy, w, h = pred[0, m], pred[1, m], pred[2, m], pred[3, m]
        boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], 1)
        sc = scores[m]
        keep = nms(boxes, sc, iou)[:max_det]
        H, W = img_bgr.shape[:2]
        out = []
        for i in keep:
            b = boxes[i].copy()
            b[[0, 2]] = np.clip((b[[0, 2]] - left) / r, 0, W)
            b[[1, 3]] = np.clip((b[[1, 3]] - top) / r, 0, H)
            out.append(([float(v) for v in b], float(sc[i])))
        return out
