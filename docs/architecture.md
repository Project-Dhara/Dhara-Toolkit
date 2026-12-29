# DHARA system architecture

**Status:** Current as of December 2026 (release branch `desktop-app-cpu-v9+`).

This document describes how the Data DHARA Toolkit is structured, how components
communicate at runtime, and which design choices apply to demos and deployments.
For stage-by-stage product behaviour, see [Pipeline overview](./pipeline/overview.md).
For install steps, see [Deployment overview](./deployment/overview.md).

## Purpose and scope

DHARA is a human-in-the-loop data cataloguing toolkit. It ingests **Excel**,
**SQL (Postgres)**, and **PDF** sources, helps stewards review and harmonise
tables, and publishes approved datasets into a shared **PostgreSQL** catalogue.
Catalogued data is exposed through the web UI, **REST** (`/api/v1`), and **MCP**
(`/mcp` HTTP and stdio).

**Core principle:** AI proposes → human reviews → human approves → DHARA
remembers the approved meaning in Postgres.

### In scope (this repository)

- Single workflow from inventory through description, harmonisation, and publish.
- Dataset inventory with configurable sequential IDs.
- Metadata against **NMDS** and **SDG** schemas (Settings).
- Classification and code harmonisation (bundled **NCO 2015** plus uploaded standards).
- Searchable catalogue browser and versioned access API.
- Optional **Windows desktop** distribution (local Postgres, API, worker, UI).
- **Docker Compose** and combined-container deployment for servers.

### Out of scope

- Replacing upstream statistical production systems.
- Hosting or training foundation models (stewards supply provider keys or optional
  local Ollama on desktop).
- File types other than Excel, PDF, and SQL intake described above.

## Deployment topologies

| Topology | Typical use | Processes | UI |
|----------|-------------|-----------|-----|
| **Docker Compose** (`make up`) | Dev / on-prem | `postgres`, `backend` (API), `worker`, `frontend` | Next.js on host :80 → API :8000 |
| **Combined image** (`app` profile) | Cloud / single host | One container: migrations + API + static UI | Same origin on :80 |
| **Windows desktop** | Steward laptop, offline-friendly | Electron supervisor: bundled Postgres, `uvicorn`, `job_worker` | Static UI served by API on loopback |

```text
                         ┌─────────────────────────────────────┐
                         │           Steward browser            │
                         │  (Console, Catalogue, Settings)    │
                         └─────────────────┬───────────────────┘
                                           │ HTTPS / JWT
              ┌────────────────────────────┼────────────────────────────┐
              ▼                            ▼                            ▼
     ┌─────────────────┐         ┌─────────────────┐         ┌─────────────────┐
     │  Next.js (web)  │         │ FastAPI backend │         │  MCP clients    │
     │  or static UI   │────────▶│  /api/*  /mcp   │◀────────│  Claude/Cursor  │
     └─────────────────┘         └────────┬────────┘         └─────────────────┘
                                           │
                        ┌──────────────────┼──────────────────┐
                        ▼                  ▼                  ▼
               ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
               │ job_worker   │   │ PostgreSQL   │   │ Object store │
               │ (extractions)│   │ + pgvector   │   │ local / GCS  │
               └──────────────┘   └──────────────┘   └──────────────┘
```

**Job execution:** Upload and extraction jobs are written to `pdf_jobs` as
`queued`. By default a **separate worker** (`python -m app.workers.job_worker`)
claims and runs them. Set `DHARA_INLINE_JOBS=1` only when running the API without
a worker (local quick tests).

## Repository layout

```text
Dhara-Toolkit/
├── docs/                    Architecture, pipeline stages, deployment guides
├── backend/                 FastAPI application (Python 3.11)
│   ├── main.py              Process entry: re-exports `app.main.app`
│   ├── app/
│   │   ├── api/routes/      HTTP routers (see API surface below)
│   │   ├── core/            Settings, JWT, crypto, permissions, exceptions
│   │   ├── db/              SQLAlchemy models and repositories
│   │   ├── schemas/         Pydantic models for OpenAPI / validation
│   │   ├── services/        Domain logic (ingestion, grouping, catalogue, …)
│   │   ├── workers/         Job queue consumer and inline runner pool
│   │   ├── mcp/             MCP tool registration and HTTP ASGI mount
│   │   └── storage/         Local filesystem and GCS object stores
│   ├── migrations/          Alembic revisions (001 … 013)
│   ├── data/                Bundled concordances and hierarchy fixtures (NCO/NIC)
│   └── tests/               Unit and Postgres integration tests
├── frontend/                Next.js 14 (App Router) Console and catalogue UI
├── desktop/                 Electron Windows supervisor and installer build
├── installers/              Released NSIS installers (Git LFS)
├── docker-compose.yml       Postgres + backend + worker + frontend
└── Dockerfile               Combined production image (optional profile)
```

## Backend application

### Entry points

| Command / mount | Role |
|-----------------|------|
| `cd backend && uvicorn main:app` | HTTP API, OpenAPI `/docs`, static UI when `DHARA_STATIC_UI_ROOT` or `backend/static` is set |
| `python -m app.workers.job_worker` | Claims queued PDF/Excel/CSV/batch jobs from Postgres |
| `python -m app.mcp` | Stdio MCP for local agents |
| `GET/POST /mcp` on the FastAPI app | Streamable HTTP MCP (same tools as stdio) |

Application factory: `app.main.create_app` wires CORS, trusted hosts, global
`AppError` handling, `api_router`, MCP lifespan, and optional SPA static files.

### Layering

| Layer | Path | Responsibility |
|-------|------|----------------|
| HTTP | `app/api/routes/` | Auth, validation, status codes, thin orchestration |
| Schemas | `app/schemas/` | Request/response models for `/docs` and type safety |
| Core | `app/core/` | `config.py` (env settings), `security`, `permissions`, `crypto` |
| Persistence | `app/db/models/`, `app/db/repositories/` | SQLAlchemy models and queries |
| Domain | `app/services/` | Ingestion, extraction, grouping, catalogue, classification |
| Infrastructure | `app/storage/`, `app/workers/` | Files, vectors, background jobs |
| Integration | `app/mcp/` | Agent-facing read tools over catalogue services |

**Convention:** New behaviour belongs in `app/services/` and is invoked from both
REST and MCP where applicable. Routes should not embed SQL or long workflows.

### HTTP API surface

Routers are aggregated in `app/api/router.py`:

| Router module | Tag / area | Notes |
|---------------|------------|--------|
| `health` | Health | `/api/live`, `/api/ready` (Postgres probe) |
| `auth` | Auth | Login, signup, `/api/me` |
| `kyds` | KYDS | Know Your Dataset survey |
| `llm_key` | Settings | Stored LLM credentials (encrypted) |
| `catalogue` | Catalogue | Composed from four sub-routers (below) |
| `pdf` | PDF | Upload, jobs, review, persist, grouping |
| `upload` | Upload | Unified upload → ingestion jobs |
| `dashboard` | Dashboard | Workspace readiness |
| `access` | Access | `/api/v1/*` published catalogue reads |

**Catalogue routes** (`app/api/routes/catalogue.py`) delegate to:

- `catalogue_extract` — batch extract, SQL extract, match, metadata fill
- `catalogue_publish` — push to catalogue, exports
- `catalogue_browse` — console catalogue list/detail
- `catalogue_standards` — classification standards upload, taxonomy, NCO suggest

Mutating catalogue and publish operations require `require_roles(*MUTATING_ROLES)`
(administrator or data steward). Reads use `require_user` or read roles as defined
per route.

### Request flow (upload → publish)

```text
POST /api/pdf/upload  or  /api/catalogue/*-extract  or  /api/upload
  └─ app/services/jobs/enqueue.py  (dispatch_extraction / dispatch_upload_batch)
       └─ queue row in pdf_jobs (status queued; PDF bytes in BYTEA when applicable)
            └─ app/workers/job_worker
                 └─ app/workers/extraction_jobs.py
                      └─ app/services/ingestion/service.py  (+ PDF / Excel / CSV adapters)

POST /api/pdf/jobs/{id}/persist-approved
  └─ app/services/jobs/pdf_review.py
       └─ repositories + app/services/grouping/  (tables, groups, embeddings)

POST /api/catalogue/batch-push
  └─ catalogue publish services → datasets + metadata_groups (+ organisation_id when set)
```

Excel/SQL paths share the Console pipeline after extract; PDF uses dedicated
review and grouping screens (`frontend` routes under `/console/...`).

### Background processing

- **Queue:** Job state lives in `pdf_jobs` (JSON payload, optional `pdf_bytes`,
  tenant columns, `metadata_ids` after publish — migration 013).
- **Worker:** Poll interval `DHARA_WORKER_POLL_SECONDS` (default in Compose ~1.5s).
  Heavy work (PyMuPDF, LLM calls, **Suggest NCO** embeddings) runs here so the API
  stays responsive.
- **Inline mode:** `DHARA_INLINE_JOBS=1` runs `submit_extraction_job` in the API
  process via `app/workers/runner.py` (dev only; not used on desktop or Compose prod).
- **NCO match jobs:** Long-running “Suggest NCO” requests use `nco_match_jobs`
  (migration 008), claimed by the worker; API returns attach tokens for polling.

## Frontend (Console)

Stack: **Next.js 14** App Router, React, Tailwind. Authenticated routes live under
`frontend/src/app/(protected)/`.

| Route area | User-facing role |
|------------|------------------|
| `/login` | JWT session |
| `/dashboard` | Workspace summary |
| `/console/*` | Files → Preview → Grouping → Metadata → Classify → Finalise |
| `/catalogue` | Published dataset browser |
| `/settings` | Configuration modules and LLM |

Client auth token and server role come from `/api/login` and `/api/me`
(`app/core/permissions.role_display`). LLM keys are saved via `POST /api/llm-key`;
the UI loads status from GET and does **not** rely on `localStorage` for secrets.

Shared pipeline helpers: `frontend/src/lib/settingsConfig.ts`, `consoleSession.ts`,
`useConsolePipeline.js`, and stage-specific components under
`frontend/src/components/console/` and `frontend/src/components/pdf/`.

## Windows desktop application

Source: `desktop/` (Electron). Shipping artifact:
`installers/DharaSetup-<version>-Windows11-x64.exe` (Git LFS). Desktop versions use
Semantic Versioning (`MAJOR.MINOR.PATCH`); see
[`desktop/README.md` — Versioning](../desktop/README.md#versioning-semver).

The desktop build bundles:

- PostgreSQL 16 + pgvector (loopback only)
- Embeddable Python 3.11 running `uvicorn main:app` with **static exported UI**
- `python -m app.workers.job_worker` (never inline jobs)
- Optional bundled Ollama + Gemma for local inference (Settings)

`ServiceSupervisor` (`desktop/src/main/supervisor.ts`) initializes data directory
under `%LOCALAPPDATA%\Dhara\`, generates per-install secrets (`JWT_SECRET`,
`LLM_CREDENTIALS_KEY`, `MCP_AUTH_TOKEN`), runs `alembic upgrade head` after
optional backup, and exposes the UI at `http://127.0.0.1:<apiPort>`.

Desktop-specific backend env is assembled in `desktop/src/main/backend-env.ts`
(including `MCP_HTTP_AUTH=token`, `STORAGE_LOCAL_PATH`, PDF CPU limits, and
worker-only `NCO_EMBEDDING_MODEL` pointing at bundled EmbeddingGemma).

Operational detail: [Windows desktop setup](./deployment/desktop-windows.md) and
`desktop/README.md`.

## Data pipeline

The logical eleven-stage pipeline (extraction through access) and Console step
mapping are documented in [Pipeline overview](./pipeline/overview.md). Architecture
and pipeline docs are aligned: configuration modules are cross-cutting, not a
numbered stage.

## Configuration modules

Stewards configure product behaviour in **Settings** before or during a Console
run. These are distinct from deploy-time environment variables (see
[Configuration](./deployment/configuration.md)).

| Module | Settings UI | Effect |
|--------|-------------|--------|
| **Dataset ID** | Dataset ID configuration | Prefix, separator, statistics domain for IDs (`{prefix}_{stats}_{NNNNN}`); counters in Postgres (migration 004) |
| **Metadata** | Metadata configuration | **NMDS** vs **SDG** schema; required fields before publish |
| **Classification codes** | Classification code configuration | Bundled NCO 2015 and uploaded standards in Postgres; harmonisation stage |
| **LLM** | MEITY-empanelled / self-hosted card | Enables reconstruction, metadata autofill, matching when configured server-side |

| Module | Primary pipeline stages |
|--------|-------------------------|
| Dataset ID | Human review (Preview) · Metadata & catalogue (publish) |
| Metadata standard | KYDS context · Publish |
| Classification codes | Harmonisation · Transformation (partial) |
| LLM | Reconstruction · Grouping assist · Metadata fill |

Implementation anchors:

- Browser prefs: `frontend/src/lib/settingsConfig.ts`
- Standards API: `catalogue_standards` routes; UI in `Settings.jsx`
- Server persistence: repositories under `app/db/repositories/` and job
  `dataset_id_config` on enqueue

## Classification and harmonisation

Classification logic lives under `app/services/classification/` and
`app/services/standards/`:

- **Standards registry** — uploaded CSV code lists, bundled NCO/NIC concordances
  under `backend/data/`
- **Hierarchy engine** — taxonomy versions and header paths (migrations 010–011)
- **NCO matching** — rule and embedding-assisted occupation suggestions; async
  jobs on desktop via `nco_match_jobs`
- **Reconcile / import validation** — steward edits and publish-time checks

Console surfaces: classify step components under
`frontend/src/components/console/classify/` and shared PDF post-preview flow on
`/console/pdf-next-steps`.

## Persistence

### PostgreSQL

- **Engine:** PostgreSQL 16 with **pgvector** (`semantic_embeddings`, HNSW in
  migration `002_indexes_hnsw`).
- **Schema authority:** Alembic migrations; request-time DDL in legacy
  `init_schema` paths is **disabled by default** (`DISABLE_REQUEST_TIME_DDL=true`
  in `app/core/config.py`). Production and desktop rely on `alembic upgrade head`.
- **Access:** SQLAlchemy pool (`app/db/session.py`) for ORM routes; legacy
  psycopg2 helpers remain for a few job-store code paths.

**Identity (stable):**

| Entity | Identifier |
|--------|------------|
| User | `users.email` PK; `users.id` UUID (`JWT` `sub`) |
| Organisation | `organisations.id` |
| Membership | `(organisation_id, user_id)` + role |
| Dataset | `datasets.dataset_id` (text) |
| Job | `pdf_jobs.job_id` (text) |

### Alembic revisions (head)

| Rev | Id | Summary |
|-----|-----|---------|
| 001 | `001_baseline` | Orgs, memberships, tenant columns, baseline tables |
| 002 | `002_indexes_hnsw` | Indexes and HNSW for embeddings |
| 003 | `003_pdf_table_snapshots` | Per-table review snapshot storage |
| 004 | `004_dataset_id_counters` | Sequential dataset ID counters |
| 005 | `005_nco_occupation_aliases` | Steward NCO aliases |
| 006 | `006_llm_base_url_model` | Self-hosted / Ollama URL and model on LLM keys |
| 007 | `007_nco_alias_nco_version` | Version-aware alias rows |
| 008 | `008_nco_match_jobs` | Async Suggest NCO job queue |
| 009 | `009_dataset_columns_schema` | Column schema on datasets |
| 010 | `010_taxonomy_versions_headers` | Taxonomy versions and standard headers |
| 011 | `011_hierarchy_nodes` | Hierarchy nodes + validation report |
| 012 | `012_pdf_tables_cache_rev` | Review revision on persisted `pdf_tables` |
| 013 | `013_pdf_jobs_metadata_ids` | Published metadata group ids on jobs |

See `backend/migrations/README.md` for operator commands.

### Job and file storage

| Store | Contents |
|-------|----------|
| `pdf_jobs` | Job JSON, status, optional PDF `BYTEA`, tenant fields |
| `pdf_tables`, groups, members | Approved tables and grouping after persist |
| `datasets`, `dataset_rows`, `metadata_groups` | Published catalogue |
| Local path (`STORAGE_LOCAL_PATH`) or GCS | Workbook exports and archives when enabled |
| `semantic_embeddings` | Ancillary vector index (not sole source of truth) |

`get_object_store()` selects **local** (default) or **gcs** from
`STORAGE_BACKEND` / `ENABLE_GCS`. PDF upload bytes remain on the job row until a
future object-key migration; exports use the object store interface.

## Security model

### Authentication

- **Login / signup** issue HS256 JWTs; `sub` is the user UUID. Lifetime default
  12 hours (`JWT_EXP_SECONDS`).
- **Passwords:** bcrypt hashes.
- **`require_user`:** Validates Bearer token, loads user and
  `ensure_membership` for default org (`DEFAULT_ORGANISATION_SLUG`, default
  `default`).
- **Signup:** Gated by `ENABLE_SIGNUP` (default true); first member can become
  administrator via `BOOTSTRAP_ADMIN_EMAIL`.

### Authorization

`app/core/permissions.py` defines:

- `MUTATING_ROLES` — administrator, data steward (ingest, review, publish)
- `READ_ROLES` — includes data user (catalogue/dashboard reads)
- `require_roles(...)` — FastAPI dependency for mutating routes

### Tenancy

- Organisation id is stored on jobs, datasets, and related rows when routes set it.
- **Access API** (`/api/v1`) and repository catalogue queries filter by the
  caller’s `organisation_id`, with legacy NULL-org rows treated as visible where
  documented in repository SQL (shared legacy catalogue).
- **PDF jobs:** List/status/result use `_job_visible_to` (email + org when tagged).
  Some review routes still key on owner email; tighten when hardening multi-tenant PDF.
- **MCP:** When `MCP_HTTP_AUTH=jwt`, HTTP handler resolves organisation from the
  Bearer token and passes `organisation_id` into the same query helpers as REST.
  Default **`MCP_HTTP_AUTH=off`** exposes **published read tools** without auth for
  connector demos; desktop installs use **`token`** + `MCP_AUTH_TOKEN`.

### LLM credentials

- Stored per user in `llm_api_keys`, encrypted with **Fernet** via
  `LLM_CREDENTIALS_KEY` (`app/core/crypto.py`, `app/db/repositories/llm_keys.py`).
- `resolve_llm_credentials` reads from server storage through
  `app/services/credentials/service.py`; **client header overrides are not used**.
- GET returns decrypted key to the **owner** for UI refill; new saves should treat
  provider keys as sensitive. Desktop auto-provisions Fernet key in `runtime.json`.
- Optional `base_url` and `model` support OpenAI-compatible and Ollama endpoints
  (migration 006).

Deploy `JWT_SECRET`, `LLM_CREDENTIALS_KEY`, and database credentials via env or
desktop `runtime.json` — never commit real values.

## Catalogue access (REST and MCP)

| Surface | Auth | Data path |
|---------|------|-----------|
| `GET /api/v1/datasets*` | JWT (`require_user`) | `app/services/catalogue/query.py` → repositories |
| MCP `search_datasets`, `get_metadata`, `get_table` | Configurable (`off` / `jwt` / `token`) | Same query module |

Stdio MCP runs as the OS user who starts `python -m app.mcp`; treat as trusted
operator access. HTTP MCP must be fronted with TLS and appropriate `MCP_HTTP_AUTH`
in production.

## Observability and operations

- Health: `/api/live` (process), `/api/ready` (database).
- Compose: separate **backend** and **worker** containers; worker required when
  `DHARA_INLINE_JOBS` is false.
- Desktop: rotating logs under `%LOCALAPPDATA%\Dhara\logs\`; pre-migrate backups in
  `backups\` (see desktop README).
- CORS and allowed hosts are configurable; desktop binds API to loopback.

## Testing and CI

`.github/workflows/backend-ci.yml`:

- Unit tests: `pytest -q -m "not postgres and not slow"` (no live Postgres).
- Integration job: Postgres service, `pytest -m postgres` for tenant and pipeline tests.

Markers include `postgres` and `slow`. CI does not replace a full steward
acceptance run on a disposable database with a real or mocked LLM.

## Known gaps (honest summary)

Product and engineering items not fully closed in this release:

| Area | Current state |
|------|----------------|
| Transformation / validation stages | Partial UI and storage; full QA layer planned |
| PDF route tenancy | Stronger org checks on every mutating PDF route still evolving |
| MCP default auth | `off` for connector ergonomics; use `jwt` or `token` in production |
| Legacy NULL `organisation_id` rows | Still visible under access rules until data backfill |
| End-to-end automated demo test | Integration tests cover slices; full upload→MCP script is manual |

Track stage-level maturity in [Pipeline overview — Implementation status](./pipeline/overview.md#implementation-status).

## Related documents

| Document | Topic |
|----------|--------|
| [Pipeline overview](./pipeline/overview.md) | Stages, Console mapping, status table |
| [Deployment overview](./deployment/overview.md) | Choose desktop, Compose, or cloud |
| [Configuration](./deployment/configuration.md) | Environment variables |
| [Windows desktop](./deployment/desktop-windows.md) | Installer and Ollama |
| [Root README](../README.md) | Quick start and structure |