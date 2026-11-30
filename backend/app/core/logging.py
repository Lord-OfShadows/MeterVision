"""
Structured (JSON lines) logging.

Usage:
    from app.core.logging import get_logger
    logger = get_logger(__name__)
    logger.info("ocr.processed", extra={"reading_id": rid, "ms": 812})

Rules for callers:
  * never log passwords, password hashes, JWTs, reset tokens or API keys;
  * avoid consumer PII (names, addresses, phone numbers) - log IDs instead.
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_RESERVED = set(
    logging.LogRecord(
        "x", logging.INFO, "x", 0, "x", None, None
    ).__dict__.keys()
) | {"message", "asctime"}

# Keys that must never reach the log output even if a caller passes them.
_REDACT_KEYS = {
    "password",
    "password_hash",
    "new_password",
    "token",
    "access_token",
    "refresh_token",
    "reset_token",
    "authorization",
    "jwt_secret",
    "service_key",
}


class JsonFormatter(logging.Formatter):

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }

        request_id = request_id_var.get()
        if request_id:
            payload["request_id"] = request_id

        for key, value in record.__dict__.items():
            if key in _RESERVED or key.startswith("_"):
                continue
            if key.lower() in _REDACT_KEYS:
                value = "[REDACTED]"
            payload[key] = value

        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            payload["exc"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


_configured = False


def configure_logging(level: str = "INFO") -> None:
    global _configured
    if _configured:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # passlib emits a noisy, harmless warning about bcrypt version probing.
    logging.getLogger("passlib").setLevel(logging.ERROR)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
