"""HTTP steward path: upload → Continue → grouping → push → classify → catalogue ZIP."""
from __future__ import annotations

import json
import time
from pathlib import Path

from sqlalchemy import text

from tests.catalog_golden.compare import (
    cell_text,
    codes_for_save,
    golden_codes_for_values,
    golden_has_classification,
    golden_has_nic,
    nic_codes_for_values,
)

PROTOCOL = {"X-Dhara-Review-Protocol": "2"}
LLM_ENV_KEYS = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "LLM_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY",
)


def continue_entry(table: dict) -> dict:
    entry = {
        "table_id": table["table_id"],
        "review_rev": table.get("review_rev") or 0,
        "title": table.get("title"),
        "rows": table.get("rows"),
        "columns": table.get("columns"),
    }
    for key in ("cell_merges", "cell_merges_explicit"):
        if key in table:
            entry[key] = table[key]
    return entry


_DONE = frozenset({"done", "completed_with_errors"})


def wait_job(client, headers, job_id: str) -> None:
    deadline = time.time() + 600
    while True:
        status = client.get(f"/api/pdf/jobs/{job_id}", headers=headers).json()
        if status.get("status") in _DONE:
            return
        assert status.get("status") not in ("error", "failed", "cancelled"), status
        assert time.time() < deadline, "extraction timed out"
        time.sleep(0.2)


def push_groups(grouped: list[dict], unmatched: list[dict], pks: list[str], filled_groups: list[dict]) -> list[dict]:
    by_uid = {}
    for group in filled_groups:
        for mt in group.get("matched_tables") or []:
            table = mt.get("table") or {}
            uid = table.get("_uid") or table.get("id")
            if uid:
                by_uid[str(uid)] = group
    groups = []
    used = set()
    for group in grouped:
        members = group.get("tables") or []
        meta_src = None
        matched = []
        for member in members:
            uid = str(member.get("id") or "")
            if not uid:
                continue
            used.add(uid)
            matched.append({"table": {"_uid": uid}})
            meta_src = meta_src or by_uid.get(uid)
        if not matched:
            continue
        meta = dict((meta_src or {}).get("metadata") or {})
        title = meta.get("title") or group.get("name") or "Untitled"
        meta.setdefault("title", title)
        meta.setdefault("product", meta.get("title"))
        groups.append({"metadata": meta, "matched_tables": matched})
    leftover = [t for t in unmatched if str(t.get("id") or "") not in used]
    for table in leftover:
        uid = str(table.get("id") or "")
        if not uid:
            continue
        title = table.get("title") or "Untitled"
        groups.append({
            "metadata": {"title": title, "product": title},
            "matched_tables": [{"table": {"_uid": uid}}],
        })
    if not groups:
        groups = [{
            "metadata": {"title": "Untitled", "product": "Untitled"},
            "matched_tables": [{"table": {"_uid": pk}} for pk in pks],
        }]
    return groups


def run_catalog_golden_flow(
    client,
    headers,
    engine,
    *,
    input_path: Path,
    input_filename: str,
    upload_type: str,
    expected_books: list[dict],
) -> tuple[bytes, bool]:
    """Drive the steward path. Returns (observed ZIP bytes, llm_autofill_skipped_no_key)."""
    from app.services.catalogue.group_export import (
        _is_industry_column,
        _is_lgd_column,
        _is_occupation_column,
    )

    golden_has_lgd = golden_has_classification(expected_books, "lgd codes")
    golden_has_nco = golden_has_classification(expected_books, "nco 2015 codes")
    golden_nic = golden_has_nic(expected_books)

    uploaded = client.post(
        "/api/upload",
        files={"file": (input_filename, input_path.read_bytes())},
        data={"type": upload_type},
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    job_id = uploaded.json()["job_id"]
    wait_job(client, headers, job_id)

    result = client.get(f"/api/pdf/jobs/{job_id}/result", headers=headers)
    assert result.status_code == 200, result.text
    tables = result.json()["tables"]
    assert tables, "no tables extracted"

    deadline = time.time() + 30
    persisted = None
    while True:
        persisted = client.post(
            f"/api/pdf/jobs/{job_id}/persist-approved",
            json={"tables": [continue_entry(t) for t in tables]},
            headers={**headers, **PROTOCOL},
        )
        if persisted.status_code == 200:
            break
        if persisted.status_code == 409 and "not finished" in persisted.text and time.time() < deadline:
            time.sleep(0.2)
            continue
        break
    assert persisted.status_code == 200, persisted.text
    assert not persisted.json().get("stale_tables"), persisted.json()

    grouping = client.get(f"/api/pdf/jobs/{job_id}/grouping", headers=headers)
    assert grouping.status_code == 200, grouping.text
    body = grouping.json()
    grouped = body.get("groups") or []
    unmatched = body.get("unmatched_tables") or []
    if not grouped:
        proposed = client.post(f"/api/pdf/jobs/{job_id}/grouping/propose", json={}, headers=headers)
        assert proposed.status_code == 200, proposed.text
        grouped = proposed.json().get("groups") or []
        unmatched = proposed.json().get("unmatched_tables") or []

    fill_groups = []
    for group in grouped:
        members = group.get("tables") or []
        fill_groups.append({
            "file_name": group.get("name") or input_filename,
            "metadata": {},
            "matched_tables": [{"table": {**member, "_uid": member.get("id")}} for member in members],
        })
    for table in unmatched:
        fill_groups.append({
            "file_name": table.get("title") or input_filename,
            "metadata": {},
            "matched_tables": [{"table": {**table, "_uid": table.get("id")}}],
        })
    filled = client.post(
        "/api/catalogue/fill-group-metadata",
        json={"groups": fill_groups, "standard": "nmds"},
        headers=headers,
    )
    assert filled.status_code == 200, filled.text
    fill_body = filled.json()

    with engine.connect() as conn:
        pks = [
            str(pk)
            for (pk,) in conn.execute(
                text(
                    "SELECT id FROM pdf_tables WHERE job_id = :j AND deleted_at IS NULL "
                    "ORDER BY table_id"
                ),
                {"j": job_id},
            )
        ]
    assert pks
    payload_groups = push_groups(grouped, unmatched, pks, fill_body.get("groups") or fill_groups)
    pushed = client.post(
        "/api/catalogue/batch-push",
        data={"groups_json": json.dumps(payload_groups), "pdf_job_id": job_id},
        headers=headers,
    )
    assert pushed.status_code == 200, pushed.text
    metadata_ids = [r["metadata_id"] for r in pushed.json()["results"] if r.get("metadata_id")]
    assert metadata_ids, pushed.json()

    for metadata_id in metadata_ids:
        classified = client.get(
            f"/api/catalogue/metadata-groups/{metadata_id}/classifications",
            headers=headers,
        )
        assert classified.status_code == 200, classified.text
        for column in classified.json().get("columns") or []:
            name = str(column.get("name") or "")
            values = [
                cell_text(row.get("value"))
                for row in (column.get("codes") or [])
                if cell_text(row.get("value"))
            ]
            if not values:
                continue
            kind = None
            matches = {}
            if golden_has_lgd and _is_lgd_column(name):
                kind = "lgd"
                matched = client.post("/api/catalogue/match-lgd", json={"values": values}, headers=headers)
                assert matched.status_code == 200, matched.text
                matches = matched.json().get("matches") or {}
            elif golden_has_nco and _is_occupation_column(name):
                kind = "nco"
                matched = client.post("/api/catalogue/match-nco", json={"values": values}, headers=headers)
                if matched.status_code == 200:
                    matches = matched.json().get("matches") or {}
            elif golden_nic:
                nic_golden = nic_codes_for_values(expected_books, values, name)
                overlap = len({v for v in values if v} & set(nic_golden))
                if _is_industry_column(name) or overlap:
                    kind = "nic"
            if not kind:
                continue
            golden = golden_codes_for_values(expected_books, values, kind, name)
            codes = codes_for_save(column.get("codes") or [], matches, golden)
            saved = client.patch(
                f"/api/catalogue/metadata-groups/{metadata_id}/classifications",
                json={"column_name": name, "codes": codes, "expand_aliases": False},
                headers=headers,
            )
            assert saved.status_code == 200, saved.text

    published = client.post(
        "/api/catalogue/release-publish",
        data={"metadata_ids_json": json.dumps(metadata_ids), "pdf_job_id": job_id},
        headers=headers,
    )
    assert published.status_code == 200, published.text

    downloaded = client.post(
        "/api/catalogue/groups/download",
        json={"metadata_ids": metadata_ids},
        headers=headers,
    )
    assert downloaded.status_code == 200, downloaded.text
    return downloaded.content, bool(fill_body.get("llm_autofill_skipped_no_key"))
