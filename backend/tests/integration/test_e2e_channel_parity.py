"""Desktop/web parity (ticket #147, scenario 6).

The same files go through the web configuration (jobs run inline, NIC/NCO
Suggest answers in the request) and the desktop configuration
(``DHARA_DESKTOP=1``, no inline jobs: extraction and Suggest are queued and the
desktop worker's own claim loop runs them). The catalogue ZIPs and the
Suggest results must be the same.

What this does not cover (see tests/fixtures/e2e/README.md): the Electron
shell, the bundled Postgres, the Windows installer and the bundled embedding
model. Those need the Windows build and a short manual checklist.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from tests.e2e.cases import case_by_id
from tests.e2e.checks import observed_dir
from tests.e2e.flow import Steward, use_channel
from tests.e2e.workbooks import assert_catalogue_matches

pytestmark = [pytest.mark.postgres, pytest.mark.e2e]

# One case per upload path: CSV, Excel, PDF, legacy-Hindi .xls.
PARITY_CASES = ["nic-some-categorical", "8rate", "testing-2", "labour-chap6c"]
EVAL = Path(__file__).resolve().parents[1] / "fixtures" / "nic_eval"


def _run(e2e_api, channel: str, case):
    client, headers, engine = e2e_api
    with use_channel(channel):
        steward = Steward(client, headers, engine, channel=channel)
        result = steward.to_catalogue(case.input_path, case.upload_type)
    if channel == "desktop":
        assert steward.worker_jobs >= 1, "desktop run did not go through the worker queue"
    (observed_dir() / f"parity-{channel}-{case.id}.zip").write_bytes(result.zip_bytes)
    return result


@pytest.mark.parametrize("case_id", PARITY_CASES)
def test_desktop_and_web_build_the_same_catalogue(e2e_api, case_id):
    case = case_by_id(case_id)
    web = _run(e2e_api, "web", case)
    desktop = _run(e2e_api, "desktop", case)
    shape = lambda tables: [(t.get("title"), len(t.get("rows") or []), len(t.get("columns") or [])) for t in tables]  # noqa: E731
    assert shape(desktop.tables) == shape(web.tables), "extracted tables differ between desktop and web"
    assert_catalogue_matches(web.zip_bytes, desktop.zip_bytes)


def _nic_values(limit: int = 80) -> list[str]:
    with (EVAL / "nic_positives.csv").open(encoding="utf-8-sig", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["standard"] == "nic_2025" and r["split"] == "holdout"]
    return [r["value"] for r in rows[:limit]]


def test_desktop_worker_suggests_the_same_nic_codes(e2e_api):
    client, headers, engine = e2e_api
    values = _nic_values()
    results = {}
    for channel in ("web", "desktop"):
        with use_channel(channel):
            steward = Steward(client, headers, engine, channel=channel)
            results[channel] = steward.match(values, steward.standard_id("nic_2025"))
            if channel == "desktop":
                assert steward.worker_jobs >= 1, "desktop Suggest did not go through the worker queue"

    def key(match):
        return (match or {}).get("code"), (match or {}).get("level"), (match or {}).get("status"), bool((match or {}).get("auto_fill"))

    diffs = {v: (key(results["web"].get(v)), key(results["desktop"].get(v))) for v in values
             if key(results["web"].get(v)) != key(results["desktop"].get(v))}
    assert not diffs, f"web vs desktop Suggest differs (code, level, status, auto_fill): {diffs}"
