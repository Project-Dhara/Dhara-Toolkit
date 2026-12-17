"""DHARA_NCO_CHILD_IDLE_SEC: 0 means never idle-kill the NCO child."""

from __future__ import annotations

from app.services.classification.nco_match_jobs import child_idle_sec


def test_child_idle_sec_zero_means_never(monkeypatch):
    monkeypatch.setenv("DHARA_NCO_CHILD_IDLE_SEC", "0")
    assert child_idle_sec() == 0.0


def test_child_idle_sec_negative_means_never(monkeypatch):
    monkeypatch.setenv("DHARA_NCO_CHILD_IDLE_SEC", "-1")
    assert child_idle_sec() == 0.0


def test_child_idle_sec_clamps_small_positive(monkeypatch):
    monkeypatch.setenv("DHARA_NCO_CHILD_IDLE_SEC", "10")
    assert child_idle_sec() == 30.0


def test_child_idle_sec_default(monkeypatch):
    monkeypatch.delenv("DHARA_NCO_CHILD_IDLE_SEC", raising=False)
    assert child_idle_sec() == 240.0
