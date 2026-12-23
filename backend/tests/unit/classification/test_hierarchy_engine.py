"""Generic hierarchy engine: parent walks, payloads, prefix edges, NCO shim."""
from __future__ import annotations

from app.services.classification.hierarchy_engine import (
    HierarchyNode,
    build_registry,
    build_result_from_registry,
    derive_nco_nodes_from_leaves,
    nco_shim_from_payload,
    optional_prefix_ok,
    result_payload,
    validate_and_rebuild,
)
from app.services.classification.standard_config import NIC_2008, NIC_2025, NCO_2015


def _nic_sample_nodes(standard_id: str):
    return [
        HierarchyNode(standard_id, "C", "section", "Manufacturing"),
        HierarchyNode(standard_id, "18", "division", "Printing…", "C", "section"),
        HierarchyNode(standard_id, "181", "group", "Printing services", "18", "division"),
        HierarchyNode(standard_id, "1811", "class", "Printing", "181", "group"),
        HierarchyNode(
            standard_id,
            "181101" if standard_id == "nic_2025" else "18111",
            "subclass",
            "Printing of newspapers",
            "1811",
            "class",
        ),
    ]


def test_ancestors_section_letter_no_prefix_required():
    reg = build_registry(_nic_sample_nodes("nic_2025"), NIC_2025)
    ancs = reg.ancestors("181101", "subclass")
    assert [a["level"] for a in ancs] == ["section", "division", "group", "class"]
    assert ancs[0]["code"] == "C"
    assert optional_prefix_ok("section", "C", "division", "18", NIC_2025) is True


def test_parent_resolution_is_standard_scoped():
    n08 = build_registry(_nic_sample_nodes("nic_2008"), NIC_2008, standard_id="nic_2008")
    n25 = build_registry(_nic_sample_nodes("nic_2025"), NIC_2025, standard_id="nic_2025")
    # Same digit code "18" exists in both — walks must not cross standards.
    a08 = n08.ancestors("18111", "subclass")
    a25 = n25.ancestors("181101", "subclass")
    assert a08[1]["code"] == "18"
    assert a25[1]["code"] == "18"
    assert n08.get("division", "18").standard_id == "nic_2008"
    assert n25.get("division", "18").standard_id == "nic_2025"


def test_result_payload_omits_nco_fields():
    body = result_payload(
        standard_id="nic_2025",
        code="181101",
        level="subclass",
        title="Printing of newspapers",
        ancestors=[{"level": "section", "code": "C", "title": "Manufacturing"}],
        division_code="SHOULD_DROP",
        occupation_code="SHOULD_DROP",
        score=0.9,
    )
    assert "division_code" not in body
    assert "occupation_code" not in body
    assert body["code"] == "181101"
    assert body["ancestors"][0]["code"] == "C"
    assert body["score"] == 0.9


def test_nco_shim_expands_ancestors_at_boundary_only():
    reg = build_registry(
        derive_nco_nodes_from_leaves(
            [
                {
                    "nco_code": "1111.0100",
                    "occupation_title": "Elected Official",
                    "division_code": "1",
                    "division_title": "Managers",
                    "subdivision_code": "11",
                    "subdivision_title": "Chief Executives",
                    "group_code": "111",
                    "group_title": "Legislators",
                    "family_code": "1111",
                    "family_title": "Legislators",
                }
            ]
        ),
        NCO_2015,
    )
    payload = build_result_from_registry(reg, "1111.0100", "occupation", score=1.0)
    assert "division_code" not in payload
    shim = nco_shim_from_payload(payload)
    assert shim["division_code"] == "1"
    assert shim["family_code"] == "1111"
    assert shim["nco_code"] == "1111.0100"


def test_validate_rebuild_nic_keeps_letter_section():
    reg = build_registry(_nic_sample_nodes("nic_2025"), NIC_2025)
    out = validate_and_rebuild(
        {"code": "181101", "level": "subclass", "status": "exact_match"},
        reg,
    )
    assert out["ancestors"][0]["code"] == "C"
    assert out.get("status") != "needs_review" or "inconsistent" not in (out.get("reason") or "")


def test_code_format_independent_per_nic_year():
    assert NIC_2008.validate_code("subclass", "01111")
    assert not NIC_2008.validate_code("subclass", "011101")
    assert NIC_2025.validate_code("subclass", "011101")
    assert not NIC_2025.validate_code("subclass", "01111")
    assert NIC_2008.validate_code("section", "U")
    # 2025 includes V; 2008 alphabet stops at U
    assert NIC_2025.validate_code("section", "V")
    assert not NIC_2008.validate_code("section", "V")
