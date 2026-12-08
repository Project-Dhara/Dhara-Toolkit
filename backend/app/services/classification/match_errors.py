"""Safe client-facing errors for classification matching (sync + async).

Unexpected exceptions are logged with full traceback and context; the client
receives a generic message. Expected ValueErrors may surface their message
when they are already steward-safe (e.g. activation blocked).
"""
from __future__ import annotations

import logging
from typing import Any, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import HTTPException as HTTPExceptionType

logger = logging.getLogger(__name__)

SAFE_UNEXPECTED_MATCH_ERROR = (
    "Matching failed for the selected classification standard. "
    "Check server logs for details."
)

SAFE_ENQUEUE_ERROR = (
    "Could not start classification matching. Check server logs for details."
)


def client_match_error_message(
    exc: BaseException,
    *,
    unexpected_fallback: str = SAFE_UNEXPECTED_MATCH_ERROR,
) -> str:
    """Pick a safe string for HTTP detail / job error."""
    if isinstance(exc, ValueError):
        msg = str(exc).strip()
        if msg:
            return msg
    return unexpected_fallback


def log_match_failure(
    exc: BaseException,
    *,
    standard_id: Any = None,
    job_id: Optional[str] = None,
    owner: Optional[str] = None,
    stage: Optional[str] = None,
    where: str = "match-nco",
) -> None:
    logger.error(
        "%s failed standard_id=%s job_id=%s owner=%s stage=%s: %s",
        where,
        standard_id,
        job_id,
        owner,
        stage,
        exc,
        exc_info=exc,
    )


def http_exception_from_match_failure(
    exc: BaseException,
    *,
    standard_id: Any = None,
    job_id: Optional[str] = None,
    owner: Optional[str] = None,
    stage: Optional[str] = None,
    where: str = "match-nco",
    unexpected_status: int = 500,
    unexpected_fallback: str = SAFE_UNEXPECTED_MATCH_ERROR,
) -> "HTTPExceptionType":
    """Map a match failure to HTTPException without rewriting existing ones.

    Callers should ``raise`` the returned exception. Existing ``HTTPException``
    instances are re-raised immediately (original status/detail preserved).
    """
    from fastapi import HTTPException

    if isinstance(exc, HTTPException):
        raise exc
    log_match_failure(
        exc,
        standard_id=standard_id,
        job_id=job_id,
        owner=owner,
        stage=stage,
        where=where,
    )
    status = 400 if isinstance(exc, ValueError) else unexpected_status
    detail = client_match_error_message(exc, unexpected_fallback=unexpected_fallback)
    http_exc = HTTPException(status, detail)
    http_exc.__cause__ = exc
    return http_exc
