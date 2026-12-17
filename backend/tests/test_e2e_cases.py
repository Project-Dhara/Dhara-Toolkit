"""Fast checks on the e2e case folders and harness (no database).

The e2e cases themselves run in tests/integration (Postgres). These catch a
broken case.yaml, a missing or orphaned file, or a drifted Classify port in
the unit job, before the slow suite starts.
"""
from __future__ import annotations

from tests.e2e.cases import CATALOGUE, all_cases
from tests.e2e.classify import AUTO_FILLED, NEEDS_REVIEW, NOT_CODED, is_standard_code, suggest_outcome
from tests.e2e.workbooks import mask_ids

LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"


def test_every_case_yaml_is_valid():
    cases = all_cases()
    assert len(cases) >= 40, len(cases)
    for case in cases:
        if case.compares_zip:
            assert case.expected_path.is_file(), f"{case.id}: missing {case.expected}"


def test_no_orphan_files_in_case_folders():
    cases = {c.folder: c for c in all_cases()}
    orphans = []
    for path in CATALOGUE.rglob("*"):
        if not path.is_file() or path.name == "case.yaml":
            continue
        case = cases.get(path.parent)
        if case is None or path.name not in {case.input, case.expected}:
            orphans.append(str(path.relative_to(CATALOGUE)))
    assert not orphans, f"files no case.yaml points at: {orphans}"


def test_small_inputs_are_real_files_not_lfs_pointers():
    for case in all_cases():
        if case.large or case.generate:
            continue
        head = case.input_path.read_bytes()[:64]
        assert not head.startswith(LFS_POINTER), f"{case.id}: per-PR input must not be in Git LFS"


def test_classify_port_matches_the_frontend_rules():
    row = {"value": "Growing of tea", "code": "", "definition": None}
    assert suggest_outcome(row, {"auto_fill": True, "code": "012701", "title": "Growing of tea"}) == (
        AUTO_FILLED, {**row, "code": "012701", "definition": "Growing of tea"},
    )
    assert suggest_outcome(row, {"auto_fill": False, "status": "needs_review", "code": "0127"})[0] == NEEDS_REVIEW
    assert suggest_outcome(row, {"auto_fill": False, "status": "needs_review"})[1] == row
    assert suggest_outcome(row, {"status": "unmatched", "reason": "No close match"})[1]["code"] == "-"
    assert suggest_outcome(row, None)[0] == NOT_CODED
    assert suggest_outcome({"value": "Grand Total"}, {"auto_fill": True, "code": "01"})[0] == NOT_CODED
    assert suggest_outcome(row, {"auto_fill": True, "code": "not-a-code"})[0] == NOT_CODED


def test_standard_code_shapes():
    for code in ("7212", "7212.0100", "01", "012701", "01111", "C"):
        assert is_standard_code(code), code
    for code in ("", "-", "W", "1234567", "12a"):
        assert not is_standard_code(code), code


def test_dataset_ids_are_masked():
    assert mask_ids("Untitled (DDI_DES_DEL_VS_00003)") == mask_ids("Untitled (DDI_KAR_SAT_IS_00051)")
    assert mask_ids("D-1 - Deaths") == "D-1 - Deaths"
