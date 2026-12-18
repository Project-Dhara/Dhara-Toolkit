"""Keep tests/ organised the way tests/README.md describes."""
from __future__ import annotations

import re

from tests.support.paths import TESTS_DIR

_SYS_PATH_HACK = "sys.path" + ".insert"  # split so this file does not match itself
# Command-line tools that live beside their data and may set up sys.path.
_SCRIPTS = {TESTS_DIR / "evals" / "nic" / "sweep.py", TESTS_DIR / "fixtures" / "edit_matrix" / "make_fixtures.py"}


def _python_files():
    return [p for p in TESTS_DIR.rglob("*.py") if "__pycache__" not in p.parts]


def test_no_tests_at_the_top_level():
    stray = sorted(p.name for p in TESTS_DIR.glob("test_*.py"))
    assert not stray, f"put these under unit/, integration/, e2e/ or evals/: {stray}"


def test_every_test_folder_is_a_package():
    missing = sorted(
        str(p.parent.relative_to(TESTS_DIR))
        for p in TESTS_DIR.rglob("test_*.py")
        if not (p.parent / "__init__.py").is_file()
    )
    assert not missing, f"add __init__.py to: {missing}"


def test_no_sys_path_hacks():
    offenders = sorted(
        str(p.relative_to(TESTS_DIR))
        for p in _python_files()
        if p not in _SCRIPTS and _SYS_PATH_HACK in p.read_text(encoding="utf-8")
    )
    assert not offenders, f"pytest.ini sets pythonpath; import from app / tests.support instead: {offenders}"


def test_unit_tests_need_no_database():
    offenders = sorted(
        str(p.relative_to(TESTS_DIR))
        for p in (TESTS_DIR / "unit").rglob("test_*.py")
        if re.search(r"pytest\.mark\.postgres", p.read_text(encoding="utf-8"))
    )
    assert not offenders, f"move tests that need Postgres to tests/integration/: {offenders}"
