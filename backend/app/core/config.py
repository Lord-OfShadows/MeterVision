"""
Application settings.

Every tunable used by the backend is declared here once and read from the
environment (or `.env`). Services must import `settings` instead of keeping
their own copies of these numbers, so the values cannot drift apart.

See `backend/.env.example` for documentation of each variable.
"""

from typing import List, Literal, Optional

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # App
    # ------------------------------------------------------------------
    APP_NAME: str = "MeterVision Backend"
    APP_VERSION: str = "1.1.0"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    # ------------------------------------------------------------------
    # Supabase
    # ------------------------------------------------------------------
    SUPABASE_URL: str
    SUPABASE_SERVICE_KEY: str
    SUPABASE_ANON_KEY: str = ""

    STORAGE_BUCKET: str = "meter-images"
    # When False, image responses carry short-lived signed URLs instead of
    # the stored public URL (use this with a private bucket).
    STORAGE_PUBLIC_BUCKET: bool = True
    STORAGE_SIGNED_URL_TTL_SECONDS: int = Field(default=3600, ge=60, le=86400)

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------
    JWT_SECRET: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=480, ge=1)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=30, ge=1)
    PASSWORD_RESET_EXPIRE_MINUTES: int = Field(default=30, ge=5, le=1440)

    # Public self-registration is disabled: accounts are created by admins.
    # When enabled, self-registered accounts are always field officers.
    ALLOW_PUBLIC_REGISTRATION: bool = False

    # ------------------------------------------------------------------
    # Password-reset e-mail delivery (optional).
    # When SMTP_HOST is empty the forgot-password endpoint still returns the
    # same generic response, stores nothing usable, and logs that delivery
    # is not configured. It never returns or logs the token.
    # ------------------------------------------------------------------
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_USE_TLS: bool = True
    PASSWORD_RESET_URL: str = ""  # e.g. https://dashboard.example.com/reset-password

    # ------------------------------------------------------------------
    # OCR / reading validation
    # ------------------------------------------------------------------
    # Confidence at or above which an OCR reading is treated as usable.
    OCR_LOW_CONFIDENCE: float = Field(default=0.70, ge=0.0, le=1.0)
    # Max absolute difference (kWh) between the OCR reading and the
    # officer-entered reading that still counts as agreement.
    OCR_MATCH_TOLERANCE: float = Field(default=1.0, ge=0.0)
    # Trained digit model: minimum per-digit confidence to be considered at
    # all, and the stronger threshold it must clear to be used when it does
    # NOT agree with EasyOCR.
    DIGIT_MODEL_MIN_CONFIDENCE: float = Field(default=0.55, ge=0.0, le=1.0)
    DIGIT_MODEL_OVERRIDE_CONFIDENCE: float = Field(default=0.90, ge=0.0, le=1.0)
    # Long side (px) the WHOLE-IMAGE EasyOCR pass is downscaled to (crops for
    # rescan, digit model and quality checks always use full resolution).
    # 0 disables. 1600 is the suggested value, but it has not been evaluated
    # on labelled meter photos yet - see docs/ML_PIPELINE.md.
    OCR_MAX_IMAGE_SIDE: int = Field(default=0, ge=0)
    # Load EasyOCR + digit model during startup instead of on first request.
    PRELOAD_MODELS: bool = True

    # ------------------------------------------------------------------
    # Meter-reading model (detector + digit reader, POST /api/v1/ml/read-meter)
    # Model files and decision thresholds: models/meter_reader/model_registry.json
    # (thresholds can be overridden with METER_READER_THRESHOLDS_JSON).
    # ------------------------------------------------------------------
    METER_READER_ENABLED: bool = True
    METER_READER_PRELOAD: bool = True
    METER_READER_DIR: str = ""          # empty = backend/models/meter_reader (madhav_model); rollback: models/meter_reader_r2
    # Engine for the post-submit photo check (POST /ocr/process/{image_id}):
    # "meter_reader" = the model above (EasyOCR is used only if it can't load),
    # "legacy" = the old EasyOCR + digit-model pipeline.
    OCR_ENGINE: Literal["meter_reader", "legacy"] = "meter_reader"

    # Laplacian-variance sharpness threshold applied to the READING CROP.
    # Not calibrated against labelled data - see backend/docs/ML_PIPELINE.md.
    BLUR_THRESHOLD: float = Field(default=60.0, ge=0.0)

    # ------------------------------------------------------------------
    # Anomaly detection
    # ------------------------------------------------------------------
    # Consumption above ANOMALY_MULTIPLIER x the consumer's average approved
    # consumption is flagged. Needs at least ANOMALY_MIN_HISTORY readings.
    ANOMALY_MULTIPLIER: float = Field(default=3.0, gt=1.0)
    ANOMALY_MIN_HISTORY: int = Field(default=3, ge=1)
    ANOMALY_HISTORY_WINDOW: int = Field(default=6, ge=1, le=24)

    # ------------------------------------------------------------------
    # Uploads
    # ------------------------------------------------------------------
    MAX_IMAGE_SIZE_MB: int = Field(default=10, ge=1, le=50)
    ALLOWED_IMAGE_TYPES: List[str] = [
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/webp",
    ]

    # ------------------------------------------------------------------
    # Sync
    # ------------------------------------------------------------------
    MAX_SYNC_RETRIES: int = Field(default=5, ge=1, le=50)
    MAX_SYNC_BATCH_SIZE: int = Field(default=50, ge=1, le=500)

    # ------------------------------------------------------------------
    # Push notifications (NOT IMPLEMENTED).
    # Notifications are stored in the database and read by the dashboard /
    # app. FCM push delivery is not wired; setting this has no effect.
    # ------------------------------------------------------------------
    FCM_SERVER_KEY: Optional[str] = None

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:8501",
    ]

    # ------------------------------------------------------------------
    # Pagination
    # ------------------------------------------------------------------
    DEFAULT_PAGE_SIZE: int = Field(default=20, ge=1, le=100)
    MAX_PAGE_SIZE: int = Field(default=100, ge=1, le=500)

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    @field_validator("JWT_SECRET")
    @classmethod
    def _jwt_secret_present(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("JWT_SECRET must not be empty.")
        return value

    @field_validator("SUPABASE_URL")
    @classmethod
    def _supabase_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("SUPABASE_URL must start with http:// or https://")
        return value.rstrip("/")

    @field_validator("ENVIRONMENT")
    @classmethod
    def _environment(cls, value: str) -> str:
        value = value.lower()
        if value not in {"development", "test", "staging", "production"}:
            raise ValueError(
                "ENVIRONMENT must be development, test, staging or production"
            )
        return value

    @model_validator(mode="after")
    def _cross_field(self) -> "Settings":
        if self.DIGIT_MODEL_OVERRIDE_CONFIDENCE < self.DIGIT_MODEL_MIN_CONFIDENCE:
            raise ValueError(
                "DIGIT_MODEL_OVERRIDE_CONFIDENCE must be >= DIGIT_MODEL_MIN_CONFIDENCE"
            )
        if self.ENVIRONMENT == "production":
            if self.DEBUG:
                raise ValueError("DEBUG must be false in production")
            # Short secrets only produce a startup warning outside production
            # (see app.main) so existing development .env files keep working.
            if len(self.JWT_SECRET) < 32:
                raise ValueError(
                    "JWT_SECRET must be at least 32 characters in production"
                )
        return self

    @property
    def max_image_bytes(self) -> int:
        return self.MAX_IMAGE_SIZE_MB * 1024 * 1024

    @property
    def smtp_configured(self) -> bool:
        return bool(self.SMTP_HOST and self.SMTP_FROM)


settings = Settings()
