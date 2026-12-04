"""
Digit reader: small CRNN with CTC (7-segment LCD / drum counters).

The architecture, preprocessing and decoding below are byte-for-byte the
ones used in training (Capstone_model: ml/annotation/sevenseg.py). Changing
any of them silently breaks the checkpoint, so they are kept together here.

Output text is the digit string the model emits (it was trained to emit the
meter value WITHOUT leading zeros; decimals / 1-10 drum digits are not part
of the label).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

IMG_H, IMG_W = 48, 192
CHARSET = "0123456789"


def _torch():
    import torch  # heavy import, keep lazy

    return torch


def build_crnn():
    torch = _torch()
    nn = torch.nn

    class CRNN(nn.Module):
        def __init__(self, n_classes: int = len(CHARSET) + 1):
            super().__init__()

            def blk(i, o, pool):
                layers = [nn.Conv2d(i, o, 3, padding=1), nn.BatchNorm2d(o), nn.ReLU(inplace=True)]
                return layers + ([nn.MaxPool2d(pool)] if pool else [])

            self.cnn = nn.Sequential(
                *blk(1, 24, 2), *blk(24, 48, 2), *blk(48, 96, (2, 1)), *blk(96, 128, (2, 1)),
                nn.Conv2d(128, 160, (3, 1)), nn.BatchNorm2d(160), nn.ReLU(inplace=True),
            )
            self.rnn = nn.LSTM(160, 96, num_layers=2, bidirectional=True, batch_first=True, dropout=0.1)
            self.fc = nn.Linear(192, n_classes)

        def forward(self, x):                  # B,1,48,192
            f = self.cnn(x)                     # B,160,1,48
            f = f.squeeze(2).permute(0, 2, 1)   # B,48,160
            return self.fc(self.rnn(f)[0])      # B,48,11 (class 0 = CTC blank)

    return CRNN()


def preprocess(crop: Image.Image):
    """Grey, aspect-preserving resize to height 48, right-pad to 192, 2-98 % percentile stretch, [-1, 1]."""
    torch = _torch()
    g = crop.convert("L")
    w = max(8, min(IMG_W, int(round(g.width * IMG_H / max(g.height, 1)))))
    g = g.resize((w, IMG_H), Image.BILINEAR)
    a = np.asarray(g).astype(np.float32)
    lo, hi = np.percentile(a, 2), np.percentile(a, 98)
    a = np.clip((a - lo) / max(hi - lo, 12.0), 0, 1)
    canvas = np.full((IMG_H, IMG_W), float(np.median(a)), np.float32)
    canvas[:, :w] = a
    return torch.from_numpy((canvas - 0.5) / 0.5)[None]


def ctc_greedy_decode(logits) -> list[tuple[str, float, list[float]]]:
    """Greedy CTC. Returns (text, min per-character probability, per-character probabilities)."""
    p = logits.softmax(-1)
    best, idx = p.max(-1)
    out = []
    for b in range(idx.shape[0]):
        chars, confs, prev = [], [], 0
        for t in range(idx.shape[1]):
            k = int(idx[b, t])
            if k != 0 and k != prev:
                chars.append(CHARSET[k - 1])
                confs.append(float(best[b, t]))
            prev = k
        out.append(("".join(chars), min(confs) if confs else 0.0, confs))
    return out


class DigitReader:
    def __init__(self, checkpoint: Path, threads: int = 2):
        torch = _torch()
        torch.set_num_threads(max(1, threads))
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        self.net = build_crnn()
        self.net.load_state_dict(state["state_dict"])
        self.net.eval()

    def logits(self, crops: list[Image.Image]) -> np.ndarray:
        """Raw CTC logits (B, 48, 11) as numpy, for verify()."""
        torch = _torch()
        with torch.no_grad():
            return self.net(torch.stack([preprocess(c) for c in crops])).numpy()

    def read(self, crops: list[Image.Image]) -> list[tuple[str, float, list[float]]]:
        if not crops:
            return []
        torch = _torch()
        with torch.no_grad():
            return ctc_greedy_decode(self.net(torch.stack([preprocess(c) for c in crops])))


# ----------------------------------------------------------------------
# ONNX reader (same CRNN, exported; input "x" (B,1,48,192), output logits (B,48,11)).
# Used for the madhav_model reader rdr_mv2. No torch needed at inference.
# ----------------------------------------------------------------------
def _preprocess_np(crop: Image.Image) -> np.ndarray:
    g = crop.convert("L")
    w = max(8, min(IMG_W, int(round(g.width * IMG_H / max(g.height, 1)))))
    g = g.resize((w, IMG_H), Image.BILINEAR)
    a = np.asarray(g).astype(np.float32)
    lo, hi = np.percentile(a, 2), np.percentile(a, 98)
    a = np.clip((a - lo) / max(hi - lo, 12.0), 0, 1)
    canvas = np.full((IMG_H, IMG_W), float(np.median(a)), np.float32)
    canvas[:, :w] = a
    return ((canvas - 0.5) / 0.5)[None]


def _softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max(-1, keepdims=True))
    return e / e.sum(-1, keepdims=True)


def ctc_greedy_decode_np(logits: np.ndarray) -> list[tuple[str, float, list[float]]]:
    p = _softmax(logits)
    idx, best = p.argmax(-1), p.max(-1)
    out = []
    for b in range(idx.shape[0]):
        chars, confs, prev = [], [], 0
        for t in range(idx.shape[1]):
            k = int(idx[b, t])
            if k != 0 and k != prev:
                chars.append(CHARSET[k - 1])
                confs.append(float(best[b, t]))
            prev = k
        out.append(("".join(chars), min(confs) if confs else 0.0, confs))
    return out


class OnnxDigitReader:
    def __init__(self, path: Path, threads: int = 2):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        opts.log_severity_level = 3
        self.sess = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.input = self.sess.get_inputs()[0].name

    def logits(self, crops: list[Image.Image]) -> np.ndarray:
        x = np.stack([_preprocess_np(c) for c in crops]).astype(np.float32)
        return self.sess.run(None, {self.input: x})[0]

    def read(self, crops: list[Image.Image]) -> list[tuple[str, float, list[float]]]:
        if not crops:
            return []
        return ctc_greedy_decode_np(self.logits(crops))


def load_reader(path: Path, threads: int = 2):
    return OnnxDigitReader(path, threads) if path.suffix.lower() == ".onnx" else DigitReader(path, threads)


# ----------------------------------------------------------------------
# verify: does the photo show THE NUMBER THE OFFICER TYPED?
# P(typed | crop) under CTC relative to the model's own best reading, median
# over the crop variants. 1.0 = as likely as the best guess, ~0 = the photo
# shows something else. Not a calibrated probability.
# ----------------------------------------------------------------------
def ctc_logprob(logits: np.ndarray, text: str) -> float:
    """log P(text | crop), CTC forward algorithm. logits: (T, 11), class 0 = blank."""
    m = logits.max(-1, keepdims=True)
    lp = logits - m - np.log(np.exp(logits - m).sum(-1, keepdims=True))
    lab = [0]
    for c in text:
        lab += [int(c) + 1, 0]
    S, T = len(lab), lp.shape[0]
    a = np.full(S, -np.inf)
    a[0] = lp[0, 0]
    if S > 1:
        a[1] = lp[0, lab[1]]
    for t in range(1, T):
        n = np.full(S, -np.inf)
        for s in range(S):
            v = a[s]
            if s >= 1:
                v = np.logaddexp(v, a[s - 1])
            if s >= 2 and lab[s] != 0 and lab[s] != lab[s - 2]:
                v = np.logaddexp(v, a[s - 2])
            n[s] = v + lp[t, lab[s]]
        a = n
    return float(np.logaddexp(a[-1], a[-2]) if S > 1 else a[-1])


def verify_score(logits: np.ndarray, typed: str) -> float:
    if logits is None or len(logits) == 0 or not typed or not typed.isdigit():
        return 0.0
    scores = []
    for l in logits:
        best = ctc_greedy_decode_np(l[None])[0][0]
        lp_t = max(ctc_logprob(l, c) for c in (typed, "0" + typed, "00" + typed))   # displays show leading zeros
        lp_b = ctc_logprob(l, best) if best else lp_t
        scores.append(float(np.exp(min(0.0, lp_t - max(lp_b, lp_t)))))
    return float(np.median(scores))
