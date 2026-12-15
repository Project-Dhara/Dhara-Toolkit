"""Null-safe string conversion for classification codes and titles.

Codes must never travel through float storage, and must never become the
literals ``\"None\"`` / ``\"nan\"``. Leading zeros are preserved by keeping
values as strings and applying standard-specific ``normalize_code`` separately.
"""

from __future__ import annotations

import math
from typing import Any, Optional

_NULL_TOKENS = frozenset({
    "",
    "none",
    "nan",
    "null",
    "<na>",
    "n/a",
    "#n/a",
    "-",
})


def is_nullish(value: Any) -> bool:
    """True for None, blank, NaN, and common spreadsheet null tokens."""
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    # pandas NA / NaT without importing pandas
    try:
        if value is getattr(type(value), "__singleton__", None):  # pragma: no cover
            return True
    except Exception:
        pass
    if isinstance(value, str):
        return value.strip().lower() in _NULL_TOKENS
    return False


def raw_code_text(value: Any) -> Optional[str]:
    """Return a stripped string for a code cell, or None if null/empty.

    Excel may yield ``float`` for numeric codes (losing leading zeros already).
    When the float is an integer value we convert via ``int`` only as an
    intermediate, then to ``str`` — never store a float. Callers must still run
    ``normalize_code`` / zero-padding for the target level.
    """
    if is_nullish(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        if value == int(value):
            value = int(value)
        else:
            # Non-integer float is not a valid taxonomy code.
            return None
    if isinstance(value, int):
        s = str(value)
    else:
        s = str(value).strip()
    if not s or s.lower() in _NULL_TOKENS:
        return None
    return s


def raw_title_text(value: Any) -> Optional[str]:
    """Return a stripped title string, or None if null/empty."""
    if is_nullish(value):
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    s = str(value).strip()
    if not s or s.lower() in _NULL_TOKENS:
        return None
    return s
