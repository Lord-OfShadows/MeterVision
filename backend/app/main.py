import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError

from app.core.config import settings
from app.core.logging import configure_logging, get_logger, request_id_var
from app.core.pagination import EXPOSED_HEADERS
from app.models.common import ErrorResponse
from app.routers import (
    anomalies,
    assignments,
    audit,
    auth,
    consumer,
    dashboard,
    images,
    lcr,
    ml,
    notifications,
    ocr,
    readings,
    sync,
    users,
)
from app.services.ai_service import registry
from app.services.meter_reader_service import meter_reader_models

configure_logging(settings.LOG_LEVEL)
logger = get_logger("app")


# =========================================================
# LIFESPAN
# =========================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("app.starting", extra={"environment": settings.ENVIRONMENT, "version": settings.APP_VERSION})

    if len(settings.JWT_SECRET) < 32:
        logger.warning("config.weak_jwt_secret", extra={"hint": "use at least 32 random characters"})
    if settings.FCM_SERVER_KEY:
        logger.warning("config.fcm_not_implemented", extra={"hint": "push delivery is not wired; key ignored"})

    if settings.PRELOAD_MODELS:
        # Model loading is blocking (and EasyOCR may download its weights on
        # first use), so run it off the event loop. Failures are logged and
        # reported by /health; they do not prevent startup.
        await run_in_threadpool(registry.preload)
    if settings.METER_READER_PRELOAD:
        # Detector + digit reader for /api/v1/ml/read-meter. A failure is logged and
        # reported by /health; the endpoint then answers 503 (never a fake reading).
        await run_in_threadpool(meter_reader_models.preload)

    yield

    logger.info("app.stopping")


# =========================================================
# APP
# =========================================================

app = FastAPI(
    title="PSPCL Meter Reading API",
    version=settings.APP_VERSION,
    description="Backend for PSPCL offline-first meter reading system",
    lifespan=lifespan,
)


# =========================================================
# MIDDLEWARE
# =========================================================

UPLOAD_PATHS = {"/images/upload", "/api/v1/ml/read-meter"}
UPLOAD_OVERHEAD_BYTES = 1024 * 1024  # multipart framing + form fields


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    token = request_id_var.set(request_id[:64])
    started = time.perf_counter()

    try:
        # Reject oversized uploads from Content-Length before the multipart
        # body is parsed. (The service also enforces the limit while reading.)
        if request.url.path in UPLOAD_PATHS:
            length = request.headers.get("content-length")
            if length and length.isdigit() and int(length) > settings.max_image_bytes + UPLOAD_OVERHEAD_BYTES:
                body = ErrorResponse(status_code=413, message=f"Image exceeds {settings.MAX_IMAGE_SIZE_MB} MB.")
                return JSONResponse(status_code=413, content={"detail": body.model_dump(mode="json")})

        response = await call_next(request)
    except Exception:
        logger.exception("http.unhandled_error", extra={"path": request.url.path, "method": request.method})
        body = ErrorResponse(status_code=500, message="Internal Server Error")
        response = JSONResponse(status_code=500, content={"detail": body.model_dump(mode="json")})

    response.headers["X-Request-ID"] = request_id
    duration_ms = int((time.perf_counter() - started) * 1000)
    if response.status_code >= 500:
        logger.error("http.request", extra={"path": request.url.path, "method": request.method,
                                             "status": response.status_code, "ms": duration_ms})
    elif response.status_code in (401, 403):
        logger.info("http.auth_denied", extra={"path": request.url.path, "method": request.method,
                                                "status": response.status_code})
    request_id_var.reset(token)
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    # Flutter web (flutter run -d chrome) picks a random port every launch;
    # allow any localhost port in development only.
    allow_origin_regex=(
        r"http://(localhost|127\.0\.0\.1):\d+"
        if settings.ENVIRONMENT == "development"
        else None
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=EXPOSED_HEADERS + ["X-Request-ID", "X-Idempotent-Replay"],
)


# =========================================================
# DATABASE ERRORS NOT HANDLED BY A SERVICE
# =========================================================

@app.exception_handler(APIError)
async def postgrest_error_handler(request: Request, exc: APIError):
    code = getattr(exc, "code", None)
    if code == "22P02":  # invalid_text_representation, e.g. malformed UUID
        status, message = 422, "Invalid identifier or value format."
    elif code == "23505":
        status, message = 409, "The record already exists."
    elif code == "23503":
        status, message = 409, "The operation conflicts with related records."
    else:
        status, message = 500, "Internal Server Error"
        logger.error("db.unhandled_error", extra={"path": request.url.path, "db_code": code})
    body = ErrorResponse(status_code=status, message=message)
    return JSONResponse(status_code=status, content={"detail": body.model_dump(mode="json")})


# =========================================================
# ROUTERS
# =========================================================

for module in (
    auth,
    users,
    consumer,
    assignments,
    readings,
    images,
    sync,
    dashboard,
    anomalies,
    lcr,
    notifications,
    ocr,
    audit,
    ml,
):
    app.include_router(module.router)


# =========================================================
# HEALTH
# =========================================================

@app.get("/health")
def health():
    status = registry.status
    degraded = (status.easyocr == "failed" or status.digit_model == "missing_or_failed"
                or meter_reader_models.status.state == "failed")
    return {
        "status": "degraded" if degraded else "ok",
        "version": settings.APP_VERSION,
        "environment": settings.ENVIRONMENT,
        "models": {
            "easyocr": status.easyocr,          # required for OCR
            "digit_model": status.digit_model,  # optional
            "meter_reader": meter_reader_models.status.state,   # /api/v1/ml/read-meter
        },
    }
