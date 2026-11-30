"""
app/services/blur_service.py

Upload-time sharpness check on the FULL photo.

Score: variance of the Laplacian of the grayscale image (higher = sharper).
This is stored as meter_images.blur_score. The OCR pipeline separately
measures the READING CROP (meter_images.crop_blur_score), and the image
quality verdict written by OCR is based on that crop measurement.

The upload-time verdict uses the same BLUR_THRESHOLD as a preliminary
signal only (it lets the field app ask for a retake). Neither threshold has
been calibrated against labelled data - see docs/ML_PIPELINE.md.
"""

import cv2
import numpy as np

from app.core.config import settings
from app.models.enums import ImageQuality


class BlurService:

    def calculate_blur_score_from_gray(self, gray: np.ndarray) -> float:
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())

    def calculate_blur_score(self, image_bytes: bytes) -> float | None:
        """Returns None when the bytes cannot be decoded as an image."""
        image = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
        if image is None:
            return None
        return self.calculate_blur_score_from_gray(image)

    def is_blurry(self, score: float) -> bool:
        return score < settings.BLUR_THRESHOLD

    def classify_quality(self, score: float) -> str:
        return ImageQuality.BLUR.value if self.is_blurry(score) else ImageQuality.OK.value
