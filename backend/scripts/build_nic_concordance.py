#!/usr/bin/env python3
"""Build NIC 2008 / 2025 leaf concordance + hierarchy node files.

Prefer corrected NIC-native CSVs (Section → … → Sub_Class). Codes are preserved
as strings with documented zero-padding. Does not invent codes to reconcile
published count discrepancies — prints a validation report.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))

from app.services.classification.code_text import raw_code_text, raw_title_text  # noqa: E402
from app.services.classification.hierarchy_engine import HierarchyNode  # noqa: E402
from app.services.classification.import_validation import validate_import  # noqa: E402
from app.services.classification.standard_config import (  # noqa: E402
    NIC_2008,
    NIC_2025,
    StandardHierarchyConfig,
)


def _cell(row: dict, *names: str):
    for name in names:
        if name in row and row.get(name) not in (None, ""):
            return row.get(name)
    for name in names:
        if name in row:
            return row.get(name)
    return None


def _build_from_rows(
    cfg: StandardHierarchyConfig,
    rows_iter,
) -> tuple[list[dict], list[HierarchyNode]]:
    leaves: list[dict] = []
    nodes: dict[tuple[str, str], HierarchyNode] = {}

    def put(level, code, title, parent_level=None, parent_code=None):
        code = cfg.normalize_code(level, code)
        title = raw_title_text(title)
        if not code or not title:
            return None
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
        return code

    for row in rows_iter:
        # NIC-native headers take precedence.
        nic_native = bool(_cell(row, "Section_Code") and _cell(row, "Sub_Class_Code"))
        if nic_native:
            sec_raw = _cell(row, "Section_Code")
            sec_t = _cell(row, "Section_Title")
            div_raw = _cell(row, "Division_Code")
            div_t = _cell(row, "Division_Title")
            grp_raw = _cell(row, "Group_Code")
            grp_t = _cell(row, "Group_Title")
            cls_raw = _cell(row, "Class_Code")
            cls_t = _cell(row, "Class_Title")
            leaf_raw = _cell(row, "Sub_Class_Code", "NIC_2008_Code", "NIC_2025_Code")
            leaf_t = _cell(row, "Sub_Class_Title", "Industry_Title", "Occupation_Title")
        else:
            # Legacy pipeline-shaped: Division=Section, SubDivision=Division, Family=Class.
            sec_raw = _cell(row, "Division_Code")
            sec_t = _cell(row, "Division_Title")
            div_raw = _cell(row, "SubDivision_Code")
            div_t = _cell(row, "SubDivision_Title")
            grp_raw = _cell(row, "Group_Code")
            grp_t = _cell(row, "Group_Title")
            cls_raw = _cell(row, "Family_Code", "Class_Code")
            cls_t = _cell(row, "Family_Title", "Class_Title")
            leaf_raw = _cell(
                row, "NIC_2008_Code", "NIC_2025_Code", "Sub_Class_Code", "NCO_2015_Code"
            )
            leaf_t = _cell(row, "Occupation_Title", "Industry_Title", "Sub_Class_Title")

        leaf = cfg.normalize_code("subclass", leaf_raw)
        leaf_title = raw_title_text(leaf_t)
        if not leaf or not leaf_title:
            continue

        sec = put("section", sec_raw, sec_t)
        div = put("division", div_raw, div_t, "section", sec)
        grp = put("group", grp_raw, grp_t, "division", div)
        cls = put("class", cls_raw, cls_t, "group", grp)
        put("subclass", leaf, leaf_title, "class", cls)

        # Storage-slot mapping for the shared matcher (division_*=section, …).
        leaves.append({
            "code": leaf,
            "title": leaf_title,
            "nco_code": leaf,
            "occupation_title": leaf_title,
            "section_code": sec or "",
            "section_title": raw_title_text(sec_t) or "",
            "division_code_nic": div or "",
            "division_title_nic": raw_title_text(div_t) or "",
            "group_code": grp or "",
            "group_title": raw_title_text(grp_t) or "",
            "class_code": cls or "",
            "class_title": raw_title_text(cls_t) or "",
            # NCO-shaped aliases used by some loaders:
            "division_code": sec or "",
            "division_title": raw_title_text(sec_t) or "",
            "subdivision_code": div or "",
            "subdivision_title": raw_title_text(div_t) or "",
            "family_code": cls or "",
            "family_title": raw_title_text(cls_t) or "",
            "qp_nos_reference": "",
        })
    return leaves, list(nodes.values())


def build_nic(cfg: StandardHierarchyConfig, src: Path) -> tuple[list[dict], list[HierarchyNode]]:
    if src.suffix.lower() in {".xlsx", ".xlsm"}:
        import openpyxl

        wb = openpyxl.load_workbook(src, read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        header = [str(h or "").strip() for h in next(rows_iter)]
        idx = {name: i for i, name in enumerate(header)}

        def dict_rows():
            for row in rows_iter:
                yield {
                    name: (row[i] if i < len(row) else None)
                    for name, i in idx.items()
                }

        return _build_from_rows(cfg, dict_rows())

    with src.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return _build_from_rows(cfg, reader)


# Back-compat aliases for callers/tests.
def build_nic_2008(src: Path) -> tuple[list[dict], list[HierarchyNode]]:
    return build_nic(NIC_2008, src)


def build_nic_2025(src: Path) -> tuple[list[dict], list[HierarchyNode]]:
    return build_nic(NIC_2025, src)


def write_outputs(
    cfg: StandardHierarchyConfig,
    leaves: list[dict],
    nodes: list[HierarchyNode],
) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    leaf_path = DATA / (cfg.concordance_filename or f"{cfg.id}_concordance.csv")
    node_path = DATA / (cfg.hierarchy_nodes_filename or f"{cfg.id}_hierarchy_nodes.json")
    # NIC-native concordance headers (parser maps into storage slots).
    fields = [
        "Section_Code", "Section_Title",
        "Division_Code", "Division_Title",
        "Group_Code", "Group_Title",
        "Class_Code", "Class_Title",
        "Sub_Class_Code", "Sub_Class_Title",
    ]
    with leaf_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in leaves:
            w.writerow({
                "Section_Code": row["section_code"],
                "Section_Title": row["section_title"],
                "Division_Code": row["division_code_nic"],
                "Division_Title": row["division_title_nic"],
                "Group_Code": row["group_code"],
                "Group_Title": row["group_title"],
                "Class_Code": row["class_code"],
                "Class_Title": row["class_title"],
                "Sub_Class_Code": row["nco_code"],
                "Sub_Class_Title": row["occupation_title"],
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
        raise SystemExit(1)


def _first_existing(candidates: tuple[Path, ...]) -> Path | None:
    return next((p for p in candidates if p.is_file()), None)


def main():
    repo = REPO
    attachments = Path(
        r"c:\Users\Sunny Rahul\.cursor\projects\c-Users-Sunny-Rahul-Desktop-Dhara-desktop-latest-Dhara\attachments\c841ce09-6d9d-4be1-8ab9-3b47ee7c3daf"
    )
    src_2008 = _first_existing((
        repo / "NIC_2008_Corrected_Hierarchy.csv",
        repo / "NIC_2008.csv",
        attachments / "NIC_2008_Corrected_Hierarchy.csv",
        attachments / "NIC_2008.csv",
        Path(r"c:\Users\Sunny Rahul\Downloads\NIC_2008.csv"),
    ))
    src_2025 = _first_existing((
        repo / "NIC_2025_Corrected_Hierarchy.csv",
        repo / "NIC_2025.csv",
        attachments / "NIC_2025_Corrected_Hierarchy.csv",
        attachments / "NIC_2025.csv",
        Path(r"c:\Users\Sunny Rahul\Downloads\NIC_2025.csv"),
        Path(r"c:\Users\Sunny Rahul\Downloads\NIC_2025.csv.xlsx"),
    ))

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
