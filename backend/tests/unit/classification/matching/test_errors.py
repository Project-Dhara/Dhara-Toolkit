"""Safe client error contract for classification matching."""
from __future__ import annotations

import pytest

from app.services.classification.match_errors import (
    SAFE_UNEXPECTED_MATCH_ERROR,
    client_match_error_message,
)


def test_value_error_message_is_client_safe():
    assert client_match_error_message(ValueError("blocked")) == "blocked"


def test_unexpected_uses_generic_message():
    assert client_match_error_message(RuntimeError("secret path")) == SAFE_UNEXPECTED_MATCH_ERROR


def test_http_exception_preserved():
    fastapi = pytest.importorskip("fastapi")
    from app.services.classification.match_errors import http_exception_from_match_failure

    with pytest.raises(fastapi.HTTPException) as ei:
        http_exception_from_match_failure(fastapi.HTTPException(418, "teapot"))
    assert ei.value.status_code == 418
    assert ei.value.detail == "teapot"


def test_unexpected_returns_500_with_cause():
    pytest.importorskip("fastapi")
    from app.services.classification.match_errors import http_exception_from_match_failure

    he = http_exception_from_match_failure(RuntimeError("secret"), standard_id=3)
    assert he.status_code == 500
    assert he.detail == SAFE_UNEXPECTED_MATCH_ERROR
    assert isinstance(he.__cause__, RuntimeError)
