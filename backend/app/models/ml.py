"""
Schemas for POST /api/v1/ml/read-meter.

Detector confidence, reader confidence, crop-variant agreement, image quality
and the decision are reported separately. None of the numbers are calibrated
probabilities (`confidence.calibrated` is always False).
"""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


class MeterReadDecision(str, Enum):
    AUTO_SUGGEST = "auto_suggest"                      # pre-fill; officer must still confirm
    NEEDS_CONFIRMATION = "needs_confirmation"          # show as a flagged suggestion
    MANUAL = "manual"                                    # no suggestion; officer types it


class MeterReadConfidence(BaseModel):
    detector: Optional[float] = Field(default=None, description="YOLO score of the chosen display box (0-1, uncalibrated)")
    reader: Optional[float] = Field(default=None, description="minimum per-digit probability of the CTC reader (0-1, uncalibrated)")
    variant_agreement: Optional[float] = Field(default=None, description="share of 7 crop variants that read the same digits")
    complete_on_wider_crop: Optional[bool] = Field(default=None, description="a crop one digit wider on each side reads the same")
    calibrated: bool = False


class MeterReadQuality(BaseModel):
    label: str = Field(description="clear | blurry | severe_blur | glare | dark | unknown")
    image_sharpness: Optional[float] = None
    image_brightness: Optional[float] = None
    glare_fraction: Optional[float] = None
    display_sharpness: Optional[float] = None
    display_contrast: Optional[float] = None


class MeterPhotoCheck(BaseModel):
    """Retake advice from the photo classifier. Advice only: the app shows `message`
    and lets the officer retake or carry on. No probabilities are exposed."""
    retake: bool = Field(description="True when a retake is advised")
    reasons: List[str] = Field(default_factory=list, description="no_meter | too_dark | glare | blur | display_not_found | unreadable")
    message: Optional[str] = Field(default=None, description="short instruction for the officer (first reason)")
    meter_type: str = Field(default="unknown", description="digital | electromechanical | no_meter | unknown (classifier)")
    readable: Optional[bool] = None


class MeterReadImageInfo(BaseModel):
    width: int
    height: int


class MeterReadResult(BaseModel):
    success: bool = Field(description="True when a candidate reading is returned (decision is not manual)")
    reading: Optional[str] = Field(default=None, description="digits of the suggested reading, no leading zeros; null when manual")
    decision: MeterReadDecision
    requires_confirmation: bool = Field(default=True, description="always True: the app must never submit a reading without the officer")
    reasons: List[str] = Field(default_factory=list, description="machine codes explaining the decision")
    warnings: List[str] = Field(default_factory=list)
    display_detected: bool
    bbox: Optional[List[float]] = Field(default=None, description="[x1, y1, x2, y2] in pixels of the uploaded image after EXIF rotation")
    display_type: str = Field(description="lit_lcd | unlit_lcd | drum | unknown (heuristic)")
    meter_type: str = Field(description="lcd | drum | unknown")
    quality: MeterReadQuality
    confidence: MeterReadConfidence
    detections: int = 0
    image: Optional[MeterReadImageInfo] = None
    model_version: str
    processing_ms: Optional[int] = None
    photo_check: Optional[MeterPhotoCheck] = Field(default=None, description="null when the model set has no classifier")


class MeterReadResponse(BaseModel):
    request_id: Optional[str] = None
    meter_id: Optional[str] = None
    account_id: Optional[str] = None
    result: MeterReadResult
