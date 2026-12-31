"""Env knobs for Classify column match-probe (never hardcoded in match_occupations)."""
from __future__ import annotations

import os


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(str(raw).strip())
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def probe_sample_size() -> int:
    return max(5, _env_int("DHARA_CLASSIFY_PROBE_SAMPLE_SIZE", 40))


def probe_min_hit_count() -> int:
    return max(1, _env_int("DHARA_CLASSIFY_PROBE_MIN_HIT_COUNT", 2))


def probe_min_hit_rate() -> float:
    return min(1.0, max(0.0, _env_float("DHARA_CLASSIFY_PROBE_MIN_HIT_RATE", 0.3)))


def probe_fuzzy_threshold() -> float:
    return min(1.0, max(0.0, _env_float("DHARA_CLASSIFY_PROBE_FUZZY_THRESHOLD", 0.72)))


def domain_strong_min_score() -> float:
    return min(1.0, max(0.0, _env_float("DHARA_CLASSIFY_DOMAIN_STRONG_MIN", 0.55)))


def domain_strong_margin() -> float:
    return min(1.0, max(0.0, _env_float("DHARA_CLASSIFY_DOMAIN_STRONG_MARGIN", 0.12)))


def domain_fallback_enabled() -> bool:
    """Weak / inconclusive domain → all-standard keyword probe (default on)."""
    return _env_bool("DHARA_CLASSIFY_DOMAIN_FALLBACK", True)


def domain_verify_all_enabled() -> bool:
    """After strong-domain probe, still keyword-verify all standards (default on)."""
    return _env_bool("DHARA_CLASSIFY_DOMAIN_VERIFY_ALL", True)


def rapidfuzz_enabled() -> bool:
    """Use rapidfuzz (WRatio) in NCO/NIC fuzzy scoring instead of difflib.

    Off by default. rapidfuzz is installed for LGD search, but NCO/NIC
    matching was tuned on the difflib path that production has always run;
    WRatio is far more lenient on short strings ("Car", "Bus" get hits).
    """
    return _env_bool("DHARA_CLASSIFY_USE_RAPIDFUZZ", False)


def probe_cache_enabled() -> bool:
    return _env_bool("DHARA_CLASSIFY_PROBE_CACHE", True)


def knobs_fingerprint() -> str:
    """Version string for cache invalidation when thresholds change."""
    parts = (
        f"ss={probe_sample_size()}",
        f"hc={probe_min_hit_count()}",
        f"hr={probe_min_hit_rate():.3f}",
        f"fz={probe_fuzzy_threshold():.3f}",
        f"ds={domain_strong_min_score():.3f}",
        f"dm={domain_strong_margin():.3f}",
        f"fb={int(domain_fallback_enabled())}",
        f"va={int(domain_verify_all_enabled())}",
        f"rf={int(rapidfuzz_enabled())}",
    )
    return "|".join(parts)
