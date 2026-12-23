# NIC (2008 / 2025) code matching — technical reference

This document describes how **National Industrial Classification (NIC)** activity text is matched to official NIC codes in Dhara Toolkit **today** (local hybrid retrieval + scoring; optional LLM only for ambiguous NCO-style flows). NIC **2008** and NIC **2025** are **two separate standards** with separate concordances, indexes, and code formats. The matcher does **not** automatically translate a 2008 code into a 2025 code (or vice versa); stewards choose which standard is active per column or per match job.

---

## 1. Standards at a glance

| Aspect | NIC 2008 | NIC 2025 |
|--------|----------|----------|
| Config key | `nic_2008` | `nic_2025` |
| Hierarchy levels | Section → Division → Group → Class → Sub-class | Same |
| Section codes | Letters `A`–`U` (21 sections) | Letters `A`–`V` (22 sections) |
| Sub-class code width | 5 digits (e.g. `01111`) | 6 digits (e.g. `011101`) |
| Bundled leaf concordance | `backend/data/nic_2008_concordance.csv` | `backend/data/nic_2025_concordance.csv` |
| Bundled hierarchy nodes | `backend/data/nic_2008_hierarchy_nodes.json` | `backend/data/nic_2025_hierarchy_nodes.json` |
| Expected leaf count (warning only) | 1304 | 1886 |
| Scoring / auto-fill weights | Shared `_NIC_WEIGHTS` / `_NIC_LEVEL_AUTO` in `standard_config.py` | Same |

Example: the activity **“Growing of wheat”** is subclass `01111` under NIC 2008 and `011101` under NIC 2025 — same hierarchy path, different leaf digitization.

---

## 2. Architecture: one pipeline, two standards

NIC reuses the **same local matching stack** built for NCO 2015 (`nco_pipeline.py`, `nco_matching.py`). Behaviour diverges through:

1. **`StandardHierarchyConfig`** — `NIC_2008` / `NIC_2025` in `standard_config.py` (code formats, prefix edges, weights, column heuristic `industry`, export headers).
2. **Active standard pin** — `set_active_config_key()` whenever a standard is loaded for matching.
3. **NIC-only modules** — `nic_scoring.py` (lineage collapse), `suggest_display.py` (Suggest chip floors), `nic_retrieval_ablation.py` (eval toggles).
4. **Residual policy** — `residual_profiles.py` profile `nic_industry` (industry-oriented aggregates and NEC handling, not occupation “worker” rules).

```mermaid
flowchart LR
  subgraph data [Data layer]
    CSV[nic_*_concordance.csv]
    JSON[nic_*_hierarchy_nodes.json]
    DB[(classification_standard_codes)]
  end
  subgraph runtime [Matching runtime]
    LOAD[load_standard_for_matching]
    IDX[build_index]
    CLS[classify_occupation]
    NIC[nic_scoring + suggest_display]
  end
  CSV --> DB
  JSON --> DB
  LOAD --> IDX
  IDX --> CLS
  CLS --> NIC
```

---

## 3. Reference data and the NCO-shaped storage slot

Official NIC CSVs use **NIC-native headers**:

`Section_Code`, `Section_Title`, `Division_Code`, …, `Sub_Class_Code`, `Sub_Class_Title`.

The shared database row shape still mirrors historical NCO column names (`nco_2015_codes` / `classification_standard_codes`). **`parse_concordance_csv()`** maps NIC-native columns into these **storage slots**:

| Storage column (DB / matcher row) | NIC semantic level |
|-----------------------------------|--------------------|
| `division_code` / `division_title` | **Section** (letter) |
| `subdivision_code` / `subdivision_title` | **Division** (2-digit) |
| `group_code` / `group_title` | **Group** (3-digit) |
| `family_code` / `family_title` | **Class** (4-digit) |
| `nco_code` / `occupation_title` | **Sub-class** (leaf) |

The pipeline still labels index documents with NCO-era level names internally (`occupation` = leaf, `family` = class, `subdivision` = division, `division` = section when the code is a letter). **`apply_canonical_levels_to_match()`** and **`validate_and_rebuild_hierarchy()`** remap API payloads to canonical NIC names (`section`, `division`, `group`, `class`, `subclass`) at the boundary.

Hierarchy nodes for NIC are loaded from pre-built JSON (not inferred from leaves alone at import). **`build_nic_concordance.py`** can regenerate concordance + nodes from corrected hierarchy CSVs in the repo root.

---

## 4. Loading and activating a standard

1. On startup / first match, **`ensure_bundled_nco_standard()`** seeds NCO 2015, NIC 2008, and NIC 2025 into `classification_standards` when bundled files exist.
2. Each classify/match request calls **`load_standard_for_matching(conn, standard_id)`**, which:
   - Rejects `activation_blocked` standards.
   - Copies that standard’s rows into the working table `nco_2015_codes`.
   - Sets **`_ACTIVE_CONFIG_KEY`** via `_set_active_config_from_standard()`.
   - Clears in-memory code/index caches.

Only **one** standard’s leaf set is in the working table at a time. Switching NIC 2008 → NIC 2025 reloads rows and rebuilds indexes on the next match.

**API entry:** `POST /api/catalogue/match-nco` (name is historical) accepts `standard_id` and runs the same pipeline for NIC. Desktop (`DHARA_DESKTOP=1`) and Docker Compose (`DHARA_NCO_ASYNC_JOBS=1`) enqueue **`nco_match_jobs`** with the same loader. Host-run non-Docker, non-desktop Suggest still returns the sync `{matches}` body.

---

## 5. Index construction (`build_index`)

For the active standard’s leaf rows, the pipeline builds:

- **Leaf index** — one document per sub-class (`level=occupation`), plus normalized titles, token sets, BM25, phrase BM25, optional embeddings.
- **Hierarchy index** — ancestor titles at division/subdivision/group/family (storage slots), used when the input supports a broader NIC level without naming a specific sub-class.

Optional **prebuilt embeddings** per standard:

```bash
cd backend
DHARA_PERSIST_EMBEDDING_INDEX=1 DHARA_DATA_DIR=./data \
  python -m scripts.build_embedding_indexes --standards nic_2008,nic_2025
```

Writes under `$DHARA_DATA_DIR/embedding_indexes/` (same vectors Suggest would encode at runtime when `NCO_EMBEDDING_MODEL` is set).

---

## 6. End-to-end match flow (`classify_occupation`)

High-level path for one activity string (e.g. a table cell or calibration `input_text`):

### 6.1 Normalization and fast paths

1. Strip, **`normalize_text`**, **`expand_abbreviations`** (limited occupational abbreviations).
2. **Exact leaf title** — single normalized match → `exact_match`, score 1.0, `auto_fill` (subject to residual policy).
3. **Enrichment alias** (if exactly one) → `alias_match`, ~0.98.
4. **Exact hierarchy title** — behaviour differs for NIC vs NCO:
   - **NCO:** shallowest unique matching level wins.
   - **NIC:** collect all same-title hits (hierarchy + leaves), **drop Section**, **collapse same-title lineages**; only if **one** survivor remains → exact match. Otherwise fall through to retrieval (avoids picking both class and sub-class with identical titles).

### 6.2 Hybrid retrieval (`_retrieve`)

When fast paths fail, multiple retrievers each produce their own ranked lists; **reciprocal rank fusion (RRF)** merges them into a deduped shortlist. NIC 2008 and NIC 2025 use the NIC-only cap **`_SHORTLIST = 50`** per index.

| Method | Role |
|--------|------|
| Exact / alias | Already in fusion if present |
| Fuzzy | `SequenceMatcher` over normalized titles (NIC-only `_FUZZY_K = 25`) |
| BM25 | Unigram title index (NIC-only `_BM25_K = 25`) |
| Phrase BM25 | Multi-word phrases (**hybrid only**; NIC-only `_PHRASE_K = 25`) |
| Semantic | Local embedding or TF-IDF fallback (NIC-only `_SEMANTIC_K = 25`) |

NCO 2015 keeps the earlier retrieve recipe: `K = 10` for fuzzy, BM25, phrase, and semantic retrieval, and shortlist `25`.

| Standard | Fuzzy K | BM25 K | Phrase K | Semantic K | Shortlist |
|----------|---------|--------|----------|------------|-----------|
| NCO 2015 | 10 | 10 | 10 | 10 | 25 |
| NIC 2008 / NIC 2025 | 25 | 25 | 25 | 25 | 50 |

**NIC ablation** (`DHARA_NIC_RETRIEVAL_ABLATION`): for active `nic_2008` / `nic_2025` only, modes `fuzzy_only`, `bm25_only`, `fuzzy_bm25`, `embedding_only`, or default `hybrid`. Lexical-only modes skip embedding fill for missing shortlist rows.

### 6.3 Scoring (`_score_pool`)

Each shortlist document gets signal scores, then a weighted **`_combine`**:

- **semantic** — cosine (embedding) or sparse similarity  
- **rerank** — cross-encoder or lexical rerank, blended with phrase alignment  
- **lexical** — max(fuzzy, BM25, phrase BM25)  
- **alias** — 1.0 if alias retrieval hit  
- **context** — optional F1 vs column/table heading tokens  
- **hierarchy** — consistency vs ancestor title tokens  

**NIC-specific:** for leaf documents (`level == occupation`) when NIC is active, combine uses **`weights["class"]`** from `NIC_*` config (not occupation/NCO weights) — see `nic_leaf_combine_weights()` in `nic_scoring.py`.

NIC family/group storage slots keep semantic `0.08`, rerank `0.35`, and lexical `0.42`. NIC subdivision/division slots keep `0.10 / 0.40 / 0.40`.

NCO 2015 family/group weights are semantic `0.15`, rerank `0.35`, and lexical `0.35`.

| Standard | Level | Semantic | Rerank | Lexical |
|----------|-------|----------|--------|---------|
| NCO 2015 | family / group | 0.15 | 0.35 | 0.35 |
| NIC 2008 / NIC 2025 | family / group | 0.08 | 0.35 | 0.42 |

Per-level weight tables live in **`standard_config._NIC_WEIGHTS`** (sub-class row exists but leaf scoring intentionally uses the **class** row).

### 6.4 NIC candidate filtering (`filter_nic_match_candidates`)

Before ranking decisions and Suggest lists, NIC applies:

1. Remove **Section** nodes (letter codes / `nic_is_section_node`).
2. **`collapse_same_title_lineage`** — among candidates with the same normalized title, drop ancestors that are dominated by a deeper code on the same title (row ancestor columns or valid zero-suffix prefix edges per `prefix_edges` in config).

This runs in **`_decide_from_pools`**, **`_mixed_alternatives`**, **`finalize_review_pick_list`**, and exact-hierarchy NIC logic.

### 6.5 Decision (`_decide_from_pools` → `_supported_groups` → `_status_for_group`)

- Picks the **deepest NIC level** the input independently supports (sub-class preferred when evidence is strong).
- **Auto-match** when score ≥ level threshold (`_LEVEL_AUTO` / `NIC level_auto`) **and** margin vs runner-up ≥ **`_MARGIN` (0.05)**.
- Otherwise **`needs_review`** or **`unmatched`**.
- **Residual** “Other / NEC” official titles are capped at review unless the input itself is residual (`_apply_residual_policy`).

Default **auto-fill score bars** (NIC `level_auto`): subclass 0.90, class 0.80, group 0.82, division 0.84, section 0.86.

### 6.6 Medium-confidence refresh

If status is `needs_review` / `unmatched`, the pipeline may **refresh hierarchy candidates** from parents of top leaf hits and embedding neighbours (`_hierarchy_review_refresh`), then re-decide or enrich **alternatives**.

### 6.7 Review UI: Suggest chips (`finalize_review_pick_list`)

For reviewable NIC results:

- Builds **`candidates`** from the **full scored pool** (not a hard top-5).
- **`filter_scored_for_suggest`** applies per-level floors from **`level_suggest`** plus global `DHARA_SUGGEST_SCORE_FLOOR` (default 0.42), caps at `DHARA_SUGGEST_MAX_CANDIDATES` (default 15).
- Primary pick is always listed first even if below floor.

NCO continues to use a simpler top-N **`_mixed_alternatives`** cap (5).

### 6.8 Hierarchy validation

Every coded result passes **`validate_and_rebuild_hierarchy()`**:

- Resolves `(level, code)` on the **standard-scoped** `HierarchyRegistry` (parent walks from bundled nodes / derived NIC nodes).
- Fills ancestor fields on the legacy-shaped payload; attaches `standard_id`, `ancestors` where applicable.
- Invalid codes → demote to `needs_review`.

---

## 7. NIC 2008 vs 2025: what changes in matching

Functionally the **algorithm is identical**; only the **active config** and **code list** change:

- Digit width validation (`validate_code`, `normalize_code`) — 5 vs 6 digit subclasses.
- Section alphabet and leaf inventory.
- Separate embedding index files when prebuilt.
- Export column headers: “NIC 2008 codes” vs “NIC 2025 codes”.

There is **no** runtime concordance bridge from 2008 codes to 2025 codes. Cross-year consistency is a **data/stewardship** concern (separate columns or re-matching under the other standard).

---

## 8. Evaluation and calibration

**`scripts/run_nic_calibration.py`** runs the **same** local pipeline as production Suggest (no LLM) against labelled CSVs (e.g. `backend/data/eval/NIC_Calibration_400.csv`, `NIC_Activity_Values_Coded.csv`):

- `--standard nic_2008` or `nic_2025`
- Writes per-run JSONL/CSV/metrics under `backend/data/eval/runs/<run_id>/`

Enable **`DHARA_DUMP_NCO_MATCHES=1`** to attach rich top-K signal breakdowns via `match_suggest_dump.py` (filename prefix `suggestions_nic_2008_*` / `suggestions_nic_2025_*`).

---

## 9. Configuration reference (environment)

| Variable | Effect on NIC matching |
|----------|-------------------------|
| `NCO_EMBEDDING_MODEL` | Enables embedding retrieval / semantic scoring (shared with NCO). |
| `HF_TOKEN` | Hub access for gated embedding models. |
| `NCO_EMBEDDING_IDLE_SEC` | Unload model after N seconds idle in-process (`0` = never). Default 480. |
| `DHARA_NCO_CHILD_IDLE_SEC` | Parent kills idle NCO child after N seconds (`0` = never). Default 240. |
| `DHARA_NIC_RETRIEVAL_ABLATION` | `hybrid` (default), `fuzzy_bm25`, `bm25_only`, `fuzzy_only`, `embedding_only`. |
| `DHARA_SUGGEST_SCORE_FLOOR` | Global minimum for NIC Suggest runners-up (default 0.42). |
| `DHARA_SUGGEST_MAX_CANDIDATES` | Max NIC Suggest chips (default 5). |
| `DHARA_DUMP_NCO_MATCHES` | Write JSONL/CSV match archives with per-signal scores. |
| `DHARA_DATA_DIR` | Bundled concordances, hierarchy JSON, embedding cache. |
| `DHARA_PERSIST_EMBEDDING_INDEX` | Build/save embedding indexes via `build_embedding_indexes`. |

Per-level Suggest floors are code constants in **`NIC_2008.level_suggest` / `NIC_2025.level_suggest`** (e.g. subclass 0.44, division 0.55).

### 9.1 AWS / server: keep EmbeddingGemma warm (ops only)

Suggest latency on a long-running server is usually **cold start** (load ~300M params, optional Hub download, catalogue encode), not ranking logic. Desktop already bundles weights and uses a longer idle TTL; server Docker often reloads unless you pin env + disk.

**Recommended production worker env** (does not change scores / chips):

1. `NCO_EMBEDDING_IDLE_SEC=0` — never unload the model inside the NCO child.
2. `DHARA_NCO_CHILD_IDLE_SEC=0` — never kill the warm child for idle TTL (otherwise the child respawns and reloads Gemma).
3. Persist weights: accept the Gemma license, set `HF_TOKEN`, keep `HF_HOME` on EBS **or** point `NCO_EMBEDDING_MODEL` at a local folder and set `HF_HUB_OFFLINE=1`.
4. `DHARA_PERSIST_EMBEDDING_INDEX=1` and persist `$DHARA_DATA_DIR/embedding_indexes/`. Once per deploy / standard refresh, build inside the Compose worker environment so `HF_HOME`, `DHARA_DATA_DIR`, model revision, and fingerprints match Suggest:
   ```bash
   docker compose stop worker
   docker compose run --rm worker python -m scripts.build_embedding_indexes --standards nco_2015,nic_2008,nic_2025
   docker compose start worker
   ```
5. Keep the **job worker** process up; do not use `DHARA_UVICORN_RELOAD=1` in prod.
6. On worker start the NCO child **pre-spawns** and calls `load_embedder()` when `NCO_EMBEDDING_MODEL` is set so the first interactive Suggest is not the loader.

PDF jobs may still preempt an idle NCO child (existing behaviour). Size RAM for a resident Gemma + indexes.

---

## 10. Key source files

| File | Responsibility |
|------|----------------|
| `app/services/classification/standard_config.py` | NIC 2008/2025 configs, weights, code formats |
| `app/services/standards/classification_standards.py` | Import, DB load, `parse_concordance_csv`, `load_standard_for_matching` |
| `app/services/classification/nco_pipeline.py` | Index, retrieval, scoring, `classify_occupation`, decisions |
| `app/services/classification/nco_matching.py` | Batch match entry, hierarchy registry, canonical level remap |
| `app/services/classification/nic_scoring.py` | Section filter, same-title lineage collapse, leaf combine weights |
| `app/services/classification/suggest_display.py` | NIC Suggest chip filtering |
| `app/services/classification/nic_retrieval_ablation.py` | Eval retrieval modes |
| `app/services/classification/hierarchy_engine.py` | Parent-linked registry, validation |
| `scripts/build_nic_concordance.py` | Regenerate bundled NIC CSV/JSON from source hierarchies |
| `scripts/run_nic_calibration.py` | Offline accuracy / threshold experiments |
| `app/api/routes/catalogue_standards.py` | HTTP match API |

---

## 11. Mental model for implementers

1. **Pick standard** → reload leaf rows → set `nic_2008` or `nic_2025` config.  
2. **Normalize text** → try exact / alias / NIC-aware exact hierarchy.  
3. **Retrieve broadly** (RRF) → **score** with NIC class-level weights on leaves.  
4. **Filter** sections and duplicate-title ancestors.  
5. **Choose depth** supported by evidence + margins → auto-fill or review.  
6. **Expose** full-pool Suggest chips on review; **validate** code against hierarchy graph.  

NIC 2008 and 2025 differ only in **which official code table** is loaded, not in the matching recipe — keeping behaviour aligned while digit lengths and section sets evolve between revisions.