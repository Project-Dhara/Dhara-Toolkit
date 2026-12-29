# Stage 7 — Harmonisation

**Status:** Partially implemented (Classify + classification standards / NCO matching)

## Purpose

Align observed meanings to **canonical concepts and official code lists**.

Example problem:

```text
Dataset A: Gender = M / F
Dataset B: Sex = Male / Female
Dataset C: Gender = 1 / 2
```

Classification already said these are “sex/gender” measures. Harmonisation asks
whether they map to one shared concept and standard codes.

## Designed flow

```text
Observed source value
  → AI interpretation
  → Canonical concept
  → Official standard / code
  → Human approval
  → Store mapping + provenance (do not overwrite source)
```

## Potential standards

```text
NMDS · LGD · NCO · NIC · domain-specific lists
```

## In this codebase

- Console **Classification & harmonisation** step (`Classify.jsx`)
- `backend/catalogue/classifications.py` — steward code lists / definitions
- `nco_matching.py` + `nco_aliases.py` — occupation matching (LLM optional)
- `classification_standards.py` — standards in
  **Settings → Classification code configuration**; codes stored in Postgres
- Working matching set still read from `nco_2015_codes` shape

**NCO 2015** is pre-configured from backend data and auto-appears (selected) in
Settings; stewards can also upload additional standards.

**LGD codes** are bundled too (read-only in Settings) and need no selection.
Matching (`lgd_matching.py` → `lgd_directory.Directory`) reads one detailed
file per state from `backend/data/lgd/states/`, plus `states_index.json` for
every other State / UT at state level only.

#### Adding a state's LGD codes

The LGD portal has no API, so each state is downloaded by hand:

1. On the LGD portal, download the state's **village-wise** list as CSV. Don't
   open and re-save it in Excel: Excel can change codes into numbers.
2. Build the state file:

   ```bash
   cd backend
   python scripts/build_lgd_state.py path/to/LGD_<State>_villages_<ddMonYYYY>.csv
   ```

   This checks the export (required columns, whole-number codes, one name per
   code, consistent parents), treats census code `0` as "none", writes
   `data/lgd/states/<code>_<state>.json` and keeps the CSV in
   `data/lgd/sources/`. Use `--check` to only validate, `--force` to replace
   an older download of the same state.
3. Run `python -m pytest tests/unit/classification/lgd`. The golden snapshot
   (`test_golden_matches.py`) fails if any existing label now matches
   differently, for example a Delhi label that becomes ambiguous. Review each
   change, then accept it with `LGD_GOLDEN_UPDATE=1` and commit the updated
   `golden/lgd_matches.json` with the new state.

Hand-written state JSON is not supported: the loader validates every state
file and skips (with a logged error) any that lacks the fields matching needs.

### Configuration modules (required for this stage)

| Module | Role |
|--------|------|
| **Classification code configuration** | Source of official / uploaded code lists used when mapping observed values |
| **MEITY-empanelled LLM** | Optional assistance for occupation / alias matching when a key is set |

Without uploaded classification standards, harmonisation has little or no code
list to match against. See [Configuration modules](./overview.md#configuration-modules).

## Design / roadmap

- Broader non-occupation standards UX
- Cross-table consistency of approved mappings
- Explicit mapping store with full provenance UI
