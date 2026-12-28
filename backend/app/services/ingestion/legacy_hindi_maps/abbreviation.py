"""Shared clean-up for legacy Hindi converters: the abbreviation mark."""
from __future__ import annotations

import re

# Legacy-font typists write the Hindi abbreviation mark with the 0 key:
# Kruti Dev "fy0" (लि॰, "limited"), "MkW0" (डॉ॰). The converters pass it on
# as an ASCII 0, giving लि0. A 0 straight after a Devanagari letter or vowel
# sign, and not followed by another digit, is that mark, not a number.
# Numbers are untouched: they never follow a letter directly ("2015", "11.3").
_ABBREVIATION_ZERO = re.compile(
    r"(?<=[\u0901-\u0903\u0905-\u0939\u093c-\u094c\u0958-\u0961])0(?![0-9\u0966-\u096f])"
)
ABBREVIATION_SIGN = "\u0970"  # ॰ DEVANAGARI ABBREVIATION SIGN


def restore_abbreviation_sign(text: str) -> str:
    """Turn the legacy 0-as-abbreviation (लि0) into ॰ (लि॰)."""
    return _ABBREVIATION_ZERO.sub(ABBREVIATION_SIGN, text)
