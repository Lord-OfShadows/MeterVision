"""
Trained digit-sequence reader for PSPCL meter reading crops.

Architecture:
MobileNetV3-Small backbone + six parallel 10-way digit heads.

Supported output format (fixed by the checkpoint, verified by loading it):
exactly 6 digits, each 0-9. The model has no "blank" class and no decimal
point, so it cannot represent readings with fewer/more than 6 digits or a
fractional part; shorter readings come out zero-padded. app.ml.fusion
ignores the model whenever OCR shows a format it cannot represent.
Changing this requires retraining (see docs/ML_PIPELINE.md); the
checkpoint must not be reinterpreted.

This file is used only for inference in the FastAPI backend.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import torch
from PIL import Image
from torch import nn
from torchvision import models, transforms


# =========================================================
# MODEL CONFIG
# =========================================================

MAX_DIGITS = 6
IMG_WIDTH = 192
IMG_HEIGHT = 64

# Default; the backend passes settings.DIGIT_MODEL_MIN_CONFIDENCE.
MIN_DIGIT_CONFIDENCE = 0.55

logger = logging.getLogger(__name__)


# =========================================================
# CHECKPOINT PATH
# =========================================================
#
# Current structure:
#
# backend/
# ├── app/
# │   └── ml/
# │       └── digit_model.py
# │
# └── models/
#     └── digit_reader.pt
#
# parents[0] = app/ml
# parents[1] = app
# parents[2] = backend
#

CHECKPOINT_PATH = (
    Path(__file__).resolve().parents[2]
    / "models"
    / "digit_reader.pt"
)


# =========================================================
# PREPROCESSING
# =========================================================

_NORMALIZE = transforms.Normalize(
    mean=[0.485, 0.456, 0.406],
    std=[0.229, 0.224, 0.225],
)


def build_transform() -> transforms.Compose:

    return transforms.Compose(
        [
            transforms.Resize(
                (IMG_HEIGHT, IMG_WIDTH)
            ),
            transforms.ToTensor(),
            _NORMALIZE,
        ]
    )


# =========================================================
# MODEL
# =========================================================

class MultiDigitNet(nn.Module):

    def __init__(
        self,
        max_digits: int = MAX_DIGITS,
        pretrained: bool = True,
        dropout: float = 0.3,
    ):

        super().__init__()

        weights = (
            models.MobileNet_V3_Small_Weights.IMAGENET1K_V1
            if pretrained
            else None
        )

        backbone = models.mobilenet_v3_small(
            weights=weights
        )

        self.features = backbone.features

        self.pool = nn.AdaptiveAvgPool2d(1)

        self.dropout = nn.Dropout(dropout)

        feat_dim = backbone.classifier[0].in_features

        self.max_digits = max_digits

        self.heads = nn.ModuleList(
            [
                nn.Linear(feat_dim, 10)
                for _ in range(max_digits)
            ]
        )


    def forward(
        self,
        x: torch.Tensor,
    ) -> torch.Tensor:

        feats = (
            self.dropout(
                self.pool(
                    self.features(x)
                ).flatten(1)
            )
        )

        return torch.stack(
            [
                head(feats)
                for head in self.heads
            ],
            dim=1,
        )


# =========================================================
# MODEL CROP
# =========================================================

def crop_for_model(
    image: Image.Image,
    bbox: tuple[
        float,
        float,
        float,
        float,
    ],
) -> Image.Image:

    from app.ml.meter_core import padded_crop

    crop, _, _ = padded_crop(
        image,
        bbox,
        pad_ratio_x=0.15,
        pad_ratio_y=0.12,
    )

    return crop


# =========================================================
# MODEL WRAPPER
# =========================================================

@dataclass
class DigitReaderModel:

    net: MultiDigitNet
    transform: transforms.Compose


    def predict(
        self,
        crop: Image.Image,
    ) -> dict | None:

        if (
            crop.width == 0
            or crop.height == 0
        ):
            return None


        x = (
            self.transform(
                crop.convert("RGB")
            )
            .unsqueeze(0)
        )


        with torch.no_grad():

            logits = self.net(x)[0]

            probs = torch.softmax(
                logits,
                dim=-1,
            )

            digit_conf, digit_idx = (
                probs.max(dim=-1)
            )


        digits = "".join(
            str(int(d))
            for d in digit_idx.tolist()
        )

        confidences = (
            digit_conf.tolist()
        )


        return {

            "text":
                digits.lstrip("0")
                or "0",

            "raw_text":
                digits,

            "confidence":
                float(
                    min(confidences)
                ),

            "mean_confidence":
                float(
                    sum(confidences)
                    / len(confidences)
                ),

            "digit_confidences":
                confidences,

        }


    def predict_region(
        self,
        image: Image.Image,
        bbox: tuple[
            float,
            float,
            float,
            float,
        ],
    ) -> dict | None:

        crop = crop_for_model(
            image,
            bbox,
        )

        return self.predict(crop)


# =========================================================
# LOAD MODEL
# =========================================================

def load_digit_model(
    checkpoint_path: Path = CHECKPOINT_PATH,
) -> DigitReaderModel | None:
    """Load the optional digit model. Returns None (and logs why) when the
    checkpoint is missing or cannot be loaded, so the pipeline falls back to
    EasyOCR-only reading instead of failing every request."""

    if not checkpoint_path.exists():
        logger.warning("ml.digit_model_missing", extra={"path": str(checkpoint_path)})
        return None

    try:
        net = MultiDigitNet(pretrained=False)
        # weights_only=True: the checkpoint is a plain state_dict, so no
        # arbitrary pickled code is executed while loading it.
        state = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
        net.load_state_dict(state, strict=True)
        net.eval()
    except Exception as exc:  # noqa: BLE001 - optional component, degrade gracefully
        logger.error(
            "ml.digit_model_load_failed",
            extra={"path": str(checkpoint_path)},
            exc_info=exc,
        )
        return None

    return DigitReaderModel(
        net=net,
        transform=build_transform(),
    )
