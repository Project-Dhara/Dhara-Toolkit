"""Every filesystem location a test needs, in one place.

Tests import these instead of building paths from ``__file__``, so a test file
can move without breaking.
"""
from __future__ import annotations

from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = TESTS_DIR.parent
REPO_DIR = BACKEND_DIR.parent

# Bundled reference data shipped with the app (concordances, crosswalks).
DATA_DIR = BACKEND_DIR / "data"

# Shared input files used by more than one test, grouped by type.
FIXTURES_DIR = TESTS_DIR / "fixtures"
EDIT_MATRIX_DIR = FIXTURES_DIR / "edit_matrix"

# File → catalogue cases: e2e/cases/<scenario>/<case_id>/ (see e2e/README.md).
E2E_DIR = TESTS_DIR / "e2e"
E2E_CASES_DIR = E2E_DIR / "cases"

# Labelled NIC evaluation set, its sweep tool and the accuracy ratchet.
NIC_EVAL_DIR = TESTS_DIR / "evals" / "nic"
