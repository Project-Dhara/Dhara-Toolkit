#!/usr/bin/env python3
"""Build NIC 2008 / 2025 leaf concordance + hierarchy node files.

Codes are preserved as strings with documented zero-padding. Does not invent
codes to reconcile published count discrepancies — prints a validation report.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT))

from app.services.classification.hierarchy_engine import HierarchyNode  # noqa: E402
from app.services.classification.import_validation import validate_import  # noqa: E402
from app.services.classification.standard_config import (  # noqa: E402
    NIC_2008,
    NIC_2025,
    StandardHierarchyConfig,
)


def _as_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val == int(val):
        val = int(val)
    return str(val).strip()


def build_nic_2008(src: Path) -> tuple[list[dict], list[HierarchyNode]]:
    cfg = NIC_2008
    leaves: list[dict] = []
    nodes: dict[tuple[str, str], HierarchyNode] = {}

    def put(level, code, title, parent_level=None, parent_code=None):
        code = cfg.normalize_code(level, code) or _as_str(code)
        title = _as_str(title)
        if not code or not title:
            return
        key = (level, code)
        if key not in nodes:
            nodes[key] = HierarchyNode(
                standard_id=cfg.id,
                code=code,
                level=level,
                title=title,
                parent_code=parent_code,
                parent_level=parent_level,
            )

    with src.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            sec = cfg.normalize_code("section", row.get("Section_Code"))
            sec_t = _as_str(row.get("Section_Title"))
            div = cfg.normalize_code("division", row.get("Division_Code"))
            div_t = _as_str(row.get("Division_Title"))
            grp = cfg.normalize_code("group", row.get("Group_Code"))
            grp_t = _as_str(row.get("Group_Title"))
            cls = cfg.normalize_code("class", row.get("Class_Code"))
            cls_t = _as_str(row.get("Class_Title"))
            leaf = cfg.normalize_code("subclass", row.get("NIC_2008_Code"))
            leaf_t = _as_str(row.get("Industry_Title"))
            if not leaf or not leaf_t:
                continue
            put("section", sec, sec_t)
            put("division", div, div_t, "section", sec)
            put("group", grp, grp_t, "division", div)
            put("class", cls, cls_t, "group", grp)
            put("subclass", leaf, leaf_t, "class", cls)
            leaves.append({
                "code": leaf,
                "title": leaf_t,
                "nco_code": leaf,
                "occupation_title": leaf_t,
                "division_code": sec,
                "division_title": sec_t,
                "subdivision_code": div,
                "subdivision_title": div_t,
                "group_code": grp,
                "group_title": grp_t,
                "family_code": cls,
                "family_title": cls_t,
                "qp_nos_reference": "",
            })
    return leaves, list(nodes.values())


def build_nic_2025(src: Path) -> tuple[list[dict], list[HierarchyNode]]:
    cfg = NIC_2025
    leaves: list[dict] = []
    nodes: dict[tuple[str, str], HierarchyNode] = {}

    def put(level, code, title, parent_level=None, parent_code=None):
        code = cfg.normalize_code(level, code) or _as_str(code)
        title = _as_str(title)
        if not code or not title:
            return
        key = (level, code)
        if key not in nodes:
            nodes[key] = HierarchyNode(
                standard_id=cfg.id,
                code=code,
                level=level,
                title=title,
                parent_code=parent_code,
                parent_level=parent_level,
            )

    if src.suffix.lower() in {".xlsx", ".xlsm"}:
        import openpyxl

        wb = openpyxl.load_workbook(src, read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        header = [str(h or "").strip() for h in next(rows_iter)]
        idx = {name: i for i, name in enumerate(header)}

        def cell(row, name):
            i = idx.get(name)
            return row[i] if i is not None and i < len(row) else None

        for row in rows_iter:
            # Pipeline-shaped: Division=Section letter, SubDivision=Division, …
            sec = cfg.normalize_code("section", cell(row, "Division_Code"))
            sec_t = _as_str(cell(row, "Division_Title"))
            div = cfg.normalize_code("division", cell(row, "SubDivision_Code"))
            div_t = _as_str(cell(row, "SubDivision_Title"))
            grp = cfg.normalize_code("group", cell(row, "Group_Code"))
            grp_t = _as_str(cell(row, "Group_Title"))
            cls = cfg.normalize_code("class", cell(row, "Family_Code"))
            cls_t = _as_str(cell(row, "Family_Title"))
            leaf = cfg.normalize_code(
                "subclass",
                cell(row, "NIC_2025_Code") or cell(row, "NCO_2015_Code"),
            )
            leaf_t = _as_str(
                cell(row, "Occupation_Title") or cell(row, "Industry_Title")
            )
            if not leaf or not leaf_t:
                continue
            put("section", sec, sec_t)
            put("division", div, div_t, "section", sec)
            put("group", grp, grp_t, "division", div)
            put("class", cls, cls_t, "group", grp)
            put("subclass", leaf, leaf_t, "class", cls)
            leaves.append({
                "code": leaf,
                "title": leaf_t,
                "nco_code": leaf,
                "occupation_title": leaf_t,
                "division_code": sec,
                "division_title": sec_t,
                "subdivision_code": div,
                "subdivision_title": div_t,
                "group_code": grp,
                "group_title": grp_t,
                "family_code": cls,
                "family_title": cls_t,
                "qp_nos_reference": "",
            })
    else:
        with src.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                sec = cfg.normalize_code(
                    "section", row.get("Section_Code") or row.get("Division_Code")
                )
                sec_t = _as_str(row.get("Section_Title") or row.get("Division_Title"))
                div = cfg.normalize_code(
                    "division",
                    row.get("Division_Code")
                    if row.get("Section_Code")
                    else row.get("SubDivision_Code"),
                )
                # When Section_* present, Division_* is NIC division.
                if row.get("Section_Code"):
                    div = cfg.normalize_code("division", row.get("Division_Code"))
                    div_t = _as_str(row.get("Division_Title"))
                    sec = cfg.normalize_code("section", row.get("Section_Code"))
                    sec_t = _as_str(row.get("Section_Title"))
                else:
                    div = cfg.normalize_code("division", row.get("SubDivision_Code"))
                    div_t = _as_str(row.get("SubDivision_Title"))
                grp = cfg.normalize_code("group", row.get("Group_Code"))
                grp_t = _as_str(row.get("Group_Title"))
                cls = cfg.normalize_code(
                    "class", row.get("Class_Code") or row.get("Family_Code")
                )
                cls_t = _as_str(row.get("Class_Title") or row.get("Family_Title"))
                leaf = cfg.normalize_code(
                    "subclass",
                    row.get("NIC_2025_Code") or row.get("Sub_Class_Code"),
                )
                leaf_t = _as_str(
                    row.get("Industry_Title") or row.get("Occupation_Title")
                )
                if not leaf or not leaf_t:
                    continue
                put("section", sec, sec_t)
                put("division", div, div_t, "section", sec)
                put("group", grp, grp_t, "division", div)
                put("class", cls, cls_t, "group", grp)
                put("subclass", leaf, leaf_t, "class", cls)
                leaves.append({
                    "code": leaf,
                    "title": leaf_t,
                    "nco_code": leaf,
                    "occupation_title": leaf_t,
                    "division_code": sec,
                    "division_title": sec_t,
                    "subdivision_code": div,
                    "subdivision_title": div_t,
                    "group_code": grp,
                    "group_title": grp_t,
                    "family_code": cls,
                    "family_title": cls_t,
                    "qp_nos_reference": "",
                })
    return leaves, list(nodes.values())


def write_outputs(
    cfg: StandardHierarchyConfig,
    leaves: list[dict],
    nodes: list[HierarchyNode],
) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    leaf_path = DATA / (cfg.concordance_filename or f"{cfg.id}_concordance.csv")
    node_path = DATA / (cfg.hierarchy_nodes_filename or f"{cfg.id}_hierarchy_nodes.json")
    # Standard-specific leaf code column (do not reuse NCO_2015_Code for NIC).
    # Title stays Occupation_Title so the shared concordance parser accepts it;
    # Industry_Title is also accepted at parse time if present.
    leaf_code_col = {
        NIC_2008.id: "NIC_2008_Code",
        NIC_2025.id: "NIC_2025_Code",
    }.get(cfg.id, "NCO_2015_Code")
    fields = [
        "Division_Code", "Division_Title",
        "SubDivision_Code", "SubDivision_Title",
        "Group_Code", "Group_Title",
        "Family_Code", "Family_Title",
        leaf_code_col, "Occupation_Title", "QP_NOS_Reference",
    ]
    with leaf_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in leaves:
            w.writerow({
                "Division_Code": row["division_code"],
                "Division_Title": row["division_title"],
                "SubDivision_Code": row["subdivision_code"],
                "SubDivision_Title": row["subdivision_title"],
                "Group_Code": row["group_code"],
                "Group_Title": row["group_title"],
                "Family_Code": row["family_code"],
                "Family_Title": row["family_title"],
                leaf_code_col: row["nco_code"],
                "Occupation_Title": row["occupation_title"],
                "QP_NOS_Reference": "",
            })
    payload = [
        {
            "standard": cfg.id,
            "code": n.code,
            "level": n.level,
            "title": n.title,
            "parent_code": n.parent_code,
            "parent_level": n.parent_level,
        }
        for n in nodes
    ]
    node_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report = validate_import(config=cfg, leaf_rows=leaves, nodes=nodes)
    report_path = DATA / f"{cfg.id}_validation_report.json"
    report_path.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {leaf_path} ({len(leaves)} leaves)")
    print(f"Wrote {node_path} ({len(nodes)} nodes)")
    print(f"Wrote {report_path}")
    print(
        f"structural_ok={report.structural_ok} "
        f"activation_blocked={report.activation_blocked} "
        f"warnings={len(report.warnings)}"
    )
    if report.source_count_discrepancy:
        print("source_count_discrepancy:", report.source_count_discrepancy)
    if not report.structural_ok:
        print("STRUCTURAL ERRORS:", report.to_dict())


def main():
    repo = ROOT.parent
    attachments = Path(
        r"c:\Users\Sunny Rahul\.cursor\projects\c-Users-Sunny-Rahul-Desktop-Dhara-desktop-latest-Dhara\attachments\c841ce09-6d9d-4be1-8ab9-3b47ee7c3daf"
    )
    src_2008_candidates = (
        repo / "NIC_2008.csv",
        attachments / "NIC_2008.csv",
        Path(r"c:\Users\Sunny Rahul\Downloads\NIC_2008.csv"),
    )
    src_2025_candidates = (
        repo / "NIC_2025.csv",
        attachments / "NIC_2025.csv",
        Path(r"c:\Users\Sunny Rahul\Downloads\NIC_2025.csv"),
        Path(r"c:\Users\Sunny Rahul\Downloads\NIC_2025.csv.xlsx"),
    )

    src_2008 = next((p for p in src_2008_candidates if p.is_file()), None)
    src_2025 = next((p for p in src_2025_candidates if p.is_file()), None)

    if src_2008:
        print("NIC_2008 source:", src_2008)
        leaves, nodes = build_nic_2008(src_2008)
        write_outputs(NIC_2008, leaves, nodes)
    else:
        print("NIC_2008 source not found")

    if src_2025:
        print("NIC_2025 source:", src_2025)
        leaves, nodes = build_nic_2025(src_2025)
        write_outputs(NIC_2025, leaves, nodes)
    else:
        print("NIC_2025 source not found")


if __name__ == "__main__":
    main()
