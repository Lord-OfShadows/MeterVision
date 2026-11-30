"""
Translate database / PostgREST errors into consistent HTTP errors.

The workflow functions in migration 015 raise messages prefixed with
MV_NOT_FOUND / MV_CONFLICT / MV_INVALID / MV_FORBIDDEN. Unique violations
(23505) map to 409. Anything else is logged and surfaced as a generic 500
without leaking internals.
"""

from __future__ import annotations

from fastapi import HTTPException

from app.core.exceptions import (
    conflict,
    forbidden,
    internal_server_error,
    not_found,
    validation_error,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

_PREFIX_MAP = {
    "MV_NOT_FOUND:": not_found,
    "MV_CONFLICT:": conflict,
    "MV_FORBIDDEN:": forbidden,
}


def error_code(exc: Exception) -> str | None:
    code = getattr(exc, "code", None)
    if code is None and exc.args and isinstance(exc.args[0], dict):
        code = exc.args[0].get("code")
    return str(code) if code is not None else None


def error_message(exc: Exception) -> str:
    message = getattr(exc, "message", None)
    if not message and exc.args:
        first = exc.args[0]
        message = first.get("message") if isinstance(first, dict) else str(first)
    return str(message or exc)


def is_unique_violation(exc: Exception) -> bool:
    return error_code(exc) == "23505"


def to_http(exc: Exception, operation: str) -> HTTPException:
    """Map a database exception to an HTTPException (never re-raises)."""
    if isinstance(exc, HTTPException):
        return exc

    message = error_message(exc)

    for prefix, factory in _PREFIX_MAP.items():
        if message.startswith(prefix):
            return factory(message[len(prefix):].strip())

    if message.startswith("MV_INVALID:"):
        return validation_error(message[len("MV_INVALID:"):].strip())

    if is_unique_violation(exc):
        return conflict("The record already exists.")

    logger.error(
        "db.operation_failed",
        extra={"operation": operation, "db_code": error_code(exc)},
        exc_info=exc,
    )
    return internal_server_error(f"Unable to {operation}.")
