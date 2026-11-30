from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.models.enums import AIClassification, ImageQuality


class ImageUploadRequest(BaseModel):
    reading_id: str
    # GPS may be unavailable in the field; null is allowed, (0, 0) is not.
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)


class ImageUploadResponse(BaseModel):
    image_id: str
    image_url: str
    # Laplacian variance of the full photo (higher = sharper)
    blur_score: Optional[float] = None
    # Preliminary verdict at upload; replaced by the OCR pipeline's verdict
    quality: ImageQuality
    # AI classification is not available until /ocr/process/{image_id}
    classification: Optional[AIClassification] = None
    # True when this exact photo was already uploaded for the reading
    duplicate: bool = False


class ImageResponse(BaseModel):
    id: str
    reading_id: str
    image_url: str
    quality: ImageQuality
    classification: Optional[AIClassification] = None
    # Full-photo sharpness (upload time)
    blur_score: Optional[float] = None
    # Reading-crop sharpness (OCR time) - basis of the quality verdict
    crop_blur_score: Optional[float] = None
    glare_ratio: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    uploaded_at: datetime
