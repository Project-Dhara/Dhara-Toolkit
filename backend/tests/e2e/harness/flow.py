"""Drive the data-steward path over HTTP, the way the web console does.

upload → wait for extraction → Continue (persist-approved) → grouping →
fill metadata → push to catalogue → (optional Classify) → publish → download.

``channel="desktop"`` reproduces the Windows app's server configuration:
``DHARA_DESKTOP=1`` and no inline jobs, so uploads and NIC/NCO matching are
queued and this harness runs the desktop worker's claim loop in-process
(``job_worker.claim_and_run_one`` / ``claim_and_run_one_nco_job``). It does not
cover the Electron shell, the bundled Postgres or the embedding model.
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import text

PROTOCOL = {"X-Dhara-Review-Protocol": "2"}
LLM_ENV_KEYS = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "LLM_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY",
)
CHANNELS = ("web", "desktop")
_DONE = frozenset({"done", "completed_with_errors"})
_FAILED = frozenset({"error", "failed", "cancelled"})
# Every case must extract well inside this. A case that needs longer is too
# big for the suite: trim its input (tests/e2e/README.md).
EXTRACTION_TIMEOUT_S = 180


@contextmanager
def use_channel(channel: str):
    """Set the server env for one channel and restore it afterwards."""
    assert channel in CHANNELS, channel
    wanted = {"DHARA_INLINE_JOBS": "1", "DHARA_DESKTOP": None}
    if channel == "desktop":
        wanted = {"DHARA_INLINE_JOBS": None, "DHARA_DESKTOP": "1"}
    saved = {k: os.environ.get(k) for k in wanted}
    try:
        for key, value in wanted.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield channel
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def drain_desktop_worker() -> int:
    """Run queued extraction and match jobs the way the desktop worker does."""
    from app.services.classification.nco_match_jobs import claim_and_run_one_nco_job
    from app.workers.job_worker import claim_and_run_one

    ran = 0
    while claim_and_run_one() or claim_and_run_one_nco_job():
        ran += 1
    return ran


@dataclass
class FlowResult:
    job_id: str
    tables: list[dict]
    metadata_ids: list[str]
    zip_bytes: bytes = b""
    llm_autofill_skipped: bool = True
    notes: list[str] = field(default_factory=list)
    extraction_s: float = 0.0  # upload until extraction finished
    total_s: float = 0.0  # upload until the catalogue ZIP is downloaded


class Steward:
    """One steward's HTTP session against the app under test."""

    def __init__(self, client, headers, engine, channel: str = "web"):
        assert channel in CHANNELS, channel
        self.client = client
        self.headers = headers
        self.engine = engine
        self.channel = channel
        self.worker_jobs = 0  # jobs the desktop worker loop ran for this steward

    # -- helpers ---------------------------------------------------------
    def _ok(self, response, what: str):
        assert response.status_code == 200, f"{what}: HTTP {response.status_code} {response.text[:500]}"
        return response.json() if response.headers.get("content-type", "").startswith("application/json") else response

    def drain(self) -> None:
        if self.channel == "desktop":
            self.worker_jobs += drain_desktop_worker()

    # -- extraction ------------------------------------------------------
    def upload(self, path: Path, upload_type: str, filename: str | None = None) -> str:
        response = self.client.post(
            "/api/upload",
            files={"file": (filename or path.name, path.read_bytes())},
            data={"type": upload_type},
            headers=self.headers,
        )
        return self._ok(response, "upload")["job_id"]

    def wait_for_extraction(self, job_id: str, timeout: float = EXTRACTION_TIMEOUT_S) -> dict:
        deadline = time.time() + timeout
        while True:
            self.drain()
            status = self._ok(self.client.get(f"/api/pdf/jobs/{job_id}", headers=self.headers), "job status")
            if status.get("status") in _DONE:
                return status
            if status.get("status") in _FAILED and "no tables" in str(status.get("message") or "").lower():
                return status  # a real outcome: the case's expect block decides
            assert status.get("status") not in _FAILED, f"extraction failed: {status}"
            assert time.time() < deadline, f"extraction timed out: {status}"
            time.sleep(0.2)

    def extracted_tables(self, job_id: str) -> list[dict]:
        body = self._ok(self.client.get(f"/api/pdf/jobs/{job_id}/result", headers=self.headers), "job result")
        return body.get("tables") or []

    def continue_review(self, job_id: str, tables: list[dict]) -> None:
        entries = []
        for t in tables:
            entry = {
                "table_id": t["table_id"],
                "review_rev": t.get("review_rev") or 0,
                "title": t.get("title"),
                "rows": t.get("rows"),
                "columns": t.get("columns"),
            }
            for key in ("cell_merges", "cell_merges_explicit"):
                if key in t:
                    entry[key] = t[key]
            entries.append(entry)
        deadline = time.time() + 30
        while True:
            response = self.client.post(
                f"/api/pdf/jobs/{job_id}/persist-approved",
                json={"tables": entries},
                headers={**self.headers, **PROTOCOL},
            )
            if response.status_code == 409 and "not finished" in response.text and time.time() < deadline:
                self.drain()
                time.sleep(0.2)
                continue
            body = self._ok(response, "persist-approved")
            assert not body.get("stale_tables"), body
            return

    # -- grouping, metadata, push ---------------------------------------
    def grouping(self, job_id: str) -> tuple[list[dict], list[dict]]:
        body = self._ok(self.client.get(f"/api/pdf/jobs/{job_id}/grouping", headers=self.headers), "grouping")
        groups, unmatched = body.get("groups") or [], body.get("unmatched_tables") or []
        if not groups:
            body = self._ok(
                self.client.post(f"/api/pdf/jobs/{job_id}/grouping/propose", json={}, headers=self.headers),
                "grouping/propose",
            )
            groups, unmatched = body.get("groups") or [], body.get("unmatched_tables") or []
        return groups, unmatched

    def fill_metadata(self, groups: list[dict], unmatched: list[dict], filename: str) -> dict:
        fill_groups = [
            {
                "file_name": g.get("name") or filename,
                "metadata": {},
                "matched_tables": [{"table": {**m, "_uid": m.get("id")}} for m in g.get("tables") or []],
            }
            for g in groups
        ] + [
            {
                "file_name": t.get("title") or filename,
                "metadata": {},
                "matched_tables": [{"table": {**t, "_uid": t.get("id")}}],
            }
            for t in unmatched
        ]
        body = self._ok(
            self.client.post(
                "/api/catalogue/fill-group-metadata",
                json={"groups": fill_groups, "standard": "nmds"},
                headers=self.headers,
            ),
            "fill-group-metadata",
        )
        body.setdefault("groups", fill_groups)
        return body

    def _table_pks(self, job_id: str) -> list[str]:
        with self.engine.connect() as conn:
            return [
                str(pk)
                for (pk,) in conn.execute(
                    text(
                        "SELECT id FROM pdf_tables WHERE job_id = :j AND deleted_at IS NULL "
                        "ORDER BY table_id"
                    ),
                    {"j": job_id},
                )
            ]

    @staticmethod
    def push_payload(groups, unmatched, pks, filled_groups) -> list[dict]:
        meta_by_uid = {}
        for group in filled_groups:
            for mt in group.get("matched_tables") or []:
                table = mt.get("table") or {}
                uid = table.get("_uid") or table.get("id")
                if uid:
                    meta_by_uid[str(uid)] = group
        payload, used = [], set()
        for group in groups:
            members = [str(m.get("id")) for m in group.get("tables") or [] if m.get("id")]
            if not members:
                continue
            used.update(members)
            source = next((meta_by_uid[u] for u in members if u in meta_by_uid), {})
            meta = dict(source.get("metadata") or {})
            meta.setdefault("title", group.get("name") or "Untitled")
            meta.setdefault("product", meta["title"])
            payload.append({"metadata": meta, "matched_tables": [{"table": {"_uid": u}} for u in members]})
        for table in unmatched:
            uid = str(table.get("id") or "")
            if not uid or uid in used:
                continue
            title = table.get("title") or "Untitled"
            payload.append({"metadata": {"title": title, "product": title}, "matched_tables": [{"table": {"_uid": uid}}]})
        if not payload:
            payload = [{
                "metadata": {"title": "Untitled", "product": "Untitled"},
                "matched_tables": [{"table": {"_uid": pk}} for pk in pks],
            }]
        return payload

    def push(self, job_id: str, groups, unmatched, filled: dict) -> list[str]:
        pks = self._table_pks(job_id)
        assert pks, "no persisted tables for job"
        payload = self.push_payload(groups, unmatched, pks, filled.get("groups") or [])
        body = self._ok(
            self.client.post(
                "/api/catalogue/batch-push",
                data={"groups_json": json.dumps(payload), "pdf_job_id": job_id},
                headers=self.headers,
            ),
            "batch-push",
        )
        ids = [r["metadata_id"] for r in body.get("results") or [] if r.get("metadata_id")]
        assert ids, body
        return ids

    # -- classify --------------------------------------------------------
    def classifications(self, metadata_id: str) -> list[dict]:
        body = self._ok(
            self.client.get(f"/api/catalogue/metadata-groups/{metadata_id}/classifications", headers=self.headers),
            "classifications",
        )
        return body.get("columns") or []

    def standards(self) -> list[dict]:
        body = self._ok(self.client.get("/api/catalogue/classification-standards", headers=self.headers), "standards")
        return body.get("standards", body) if isinstance(body, dict) else body

    def standard_id(self, config_key: str) -> int:
        for row in self.standards():
            if str(row.get("config_key") or "") == config_key:
                return int(row["id"])
        raise AssertionError(f"classification standard {config_key!r} is not registered")

    def match(self, values: list[str], standard_id: int, timeout: float = EXTRACTION_TIMEOUT_S) -> dict:
        """Suggest codes. Web answers inline; desktop queues a worker job."""
        body = self._ok(
            self.client.post(
                "/api/catalogue/match-nco",
                json={"values": values, "standard_id": standard_id},
                headers=self.headers,
            ),
            "match-nco",
        )
        if "matches" in body and body.get("status") in (None, "done"):
            return body["matches"]
        job_id = body.get("job_id")
        assert job_id, body
        deadline = time.time() + timeout
        while True:
            self.drain()
            job = self._ok(self.client.get(f"/api/catalogue/match-nco/{job_id}", headers=self.headers), "match job")
            if job.get("status") == "done":
                return job.get("matches") or {}
            assert job.get("status") not in ("error", "failed", "cancelled"), job
            assert time.time() < deadline, f"match job timed out: {job}"
            time.sleep(0.2)

    def save_codes(self, metadata_id: str, column: str, codes: list[dict]) -> None:
        self._ok(
            self.client.patch(
                f"/api/catalogue/metadata-groups/{metadata_id}/classifications",
                json={"column_name": column, "codes": codes, "expand_aliases": False},
                headers=self.headers,
            ),
            "save classifications",
        )

    # -- publish ---------------------------------------------------------
    def publish(self, job_id: str, metadata_ids: list[str]) -> None:
        self._ok(
            self.client.post(
                "/api/catalogue/release-publish",
                data={"metadata_ids_json": json.dumps(metadata_ids), "pdf_job_id": job_id},
                headers=self.headers,
            ),
            "release-publish",
        )

    def download(self, metadata_ids: list[str]) -> bytes:
        response = self.client.post(
            "/api/catalogue/groups/download", json={"metadata_ids": metadata_ids}, headers=self.headers
        )
        assert response.status_code == 200, f"download: HTTP {response.status_code} {response.text[:500]}"
        return response.content

    # -- whole path ------------------------------------------------------
    def to_catalogue(self, path: Path, upload_type: str, *, classify=None) -> FlowResult:
        """Upload ``path`` and take it all the way to a downloaded catalogue ZIP.

        ``classify(steward, metadata_ids)`` runs between push and publish.
        """
        started = time.monotonic()
        job_id = self.upload(path, upload_type)
        status = self.wait_for_extraction(job_id)
        extraction_s = time.monotonic() - started
        tables = self.extracted_tables(job_id) if status.get("status") in _DONE else []
        result = FlowResult(job_id=job_id, tables=tables, metadata_ids=[], extraction_s=extraction_s)
        if not tables:
            result.total_s = time.monotonic() - started
            return result
        self.continue_review(job_id, tables)
        groups, unmatched = self.grouping(job_id)
        filled = self.fill_metadata(groups, unmatched, path.name)
        result.llm_autofill_skipped = bool(filled.get("llm_autofill_skipped_no_key", True))
        result.metadata_ids = self.push(job_id, groups, unmatched, filled)
        if classify is not None:
            classify(self, result.metadata_ids)
        self.publish(job_id, result.metadata_ids)
        result.zip_bytes = self.download(result.metadata_ids)
        result.total_s = time.monotonic() - started
        return result
