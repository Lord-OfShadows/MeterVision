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

    def read(self, crops: list[Image.Image]) -> list[tuple[str, float, list[float]]]:
        if not crops:
            return []
        torch = _torch()
        with torch.no_grad():
            return ctc_greedy_decode(self.net(torch.stack([preprocess(c) for c in crops])))
