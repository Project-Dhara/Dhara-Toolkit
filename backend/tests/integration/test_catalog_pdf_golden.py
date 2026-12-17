"""PDF → catalogue golden checks (ticket #147, scenario 3).

Each case is listed in ``fixtures/catalog_e2e/manifest.yaml`` (pdf) and
paired as ``pdf/inputs`` + ``pdf/expected``. The shared steward harness
drives upload → Continue → grouping → metadata fill → push → Classify
LGD/NCO/NIC when the golden ZIP has those columns → publish → download.

Run from ``backend/`` with a migrated Postgres::

    pytest -q -m postgres tests/integration/test_catalog_pdf_golden.py
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.catalog_golden.compare import assert_catalog_zip_matches, load_zip_workbooks
from tests.catalog_golden.steward_flow import run_catalog_golden_flow

pytestmark = [pytest.mark.postgres, pytest.mark.golden, pytest.mark.slow]

ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "catalog_e2e"
PDF = ROOT / "pdf"
MANIFEST = yaml.safe_load((ROOT / "manifest.yaml").read_text(encoding="utf-8"))
CASES = tuple(
    pytest.param(row["input"], row["expected"], id=row["id"])
    for row in MANIFEST["pdf"]
)


@pytest.mark.parametrize("input_name,expected_name", CASES)
def test_pdf_reaches_catalog_zip(catalog_steward_api, input_name, expected_name):
    input_path = PDF / "inputs" / input_name
    expected_path = PDF / "expected" / expected_name
    assert input_path.is_file(), input_path
    assert expected_path.is_file(), expected_path
    client, headers, engine, data_dir = catalog_steward_api
    expected_books = load_zip_workbooks(expected_path.read_bytes())

    observed, fill_skipped = run_catalog_golden_flow(
        client,
        headers,
        engine,
        input_path=input_path,
        input_filename=input_name,
        upload_type="pdf",
        expected_books=expected_books,
    )
    observed_path = Path(data_dir) / f"observed_{expected_name}"
    observed_path.write_bytes(observed)
    assert_catalog_zip_matches(
        expected_books,
        observed,
        fill_skipped=fill_skipped,
        observed_path=str(observed_path),
    )
