"""Document sync/async safe error strings expected by the Classify UI."""
from __future__ import annotations

from app.services.classification.match_errors import SAFE_UNEXPECTED_MATCH_ERROR, client_match_error_message


def test_async_job_error_uses_same_client_message_helper():
    # Worker finish_job(error=…) must use client_match_error_message, not str(exc).
    assert client_match_error_message(KeyError(0)) == SAFE_UNEXPECTED_MATCH_ERROR
    assert "0" not in client_match_error_message(KeyError(0))
