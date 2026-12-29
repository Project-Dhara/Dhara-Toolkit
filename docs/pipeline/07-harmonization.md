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
every other State / UT at state level only. Detailed codes are bundled for
Delhi, Goa, Haryana, Karnataka, Uttar Pradesh and West Bengal (about 218,000
entities). The directory is built in the background at startup (about 16 s
with these states; `LGD_WARM_ON_STARTUP=0` turns that off).

#### Matching within states

Place names repeat across states (most Haryana and Karnataka district names
are also sub-district and town names, and "Rampur" is a village in dozens of
districts), so Suggest LGD codes matches each column **within a scope**,
chosen in the suggestion panel under *Match within*:

- **Auto** (default) works out the column's states by counting, no model:
  each value that matches by code or exact/normalized name in exactly one
  state votes for it. A district, sub-district or town candidate outweighs
  same-named villages elsewhere ("Agra" is also a village in West Bengal);
  a value with only village or ward candidates counts half. With at least 3
  votes, one state with 80% of them, or up to 3 states that together have
  80%, become the scope; otherwise all states. The panel says what it found,
  for example "Auto: Haryana (6 of 6 clear matches)".
- **All states** matches against everything. Then a partial-name hit on a
  village or ward is not auto-filled.
- **Choose states** matches only within the states ticked (for tables that
  span a known set of states).

State/UT nodes always stay in scope. Within the scope, two tie-breakers
settle ambiguous values from the rest of the column: the column's entity
type (a value with exactly one candidate of the type most values can be,
such as "Mysuru" in a district column; a tie settles nothing unless one tied
type is district), then a unique State/UT candidate ("Bihar", code "7").
Aggregate labels (India, Total, Grand Total, All India, …) are never matched.
The API takes the same `scope` on `POST /api/catalogue/match-lgd`; without
it the old response shape is kept.

#### Adding a state's LGD codes

The LGD portal has no API, so each state is downloaded by hand:

1. On the LGD portal, download the state's exports. The **village** list is
   required (CSV and/or the Excel download; given both, they are
   cross-checked). Also useful: districts, sub-districts, urban local bodies,
   urban local bodies and wards, and the village to gram panchayat mapping.
   Don't open and re-save files in Excel: it can change codes into numbers.
2. Build the state file from the files and/or the download folder:

   ```bash
   cd backend
   python scripts/build_lgd_state.py LGD_<State>_villages_<ddMonYYYY>.csv ~/Downloads/downloadDir<...>/
   ```

   The script works out what each file is from its title and lists every
   file as used or skipped, with the reason. It checks the exports (required
   columns, whole-number codes, one name per code, consistent parents, the
   same villages in every village export, wards under known bodies), treats
   census code `0` as "none" and writes `data/lgd/states/<code>_<state>.json.gz`
   (compact, gzipped JSON). The exports are only read once and are not
   committed: the state file lists each export it used (file name, kind,
   download date, rows, SHA-256) under `sources`. Districts and
   sub-districts with no villages (a wholly urban district like Kolkata) are
   kept. Use `--check` to only validate, `--force` to replace an older
   download.

   What goes in, and why some exports are left out:

   | Export | In the state file |
   |---|---|
   | Villages, districts, sub-districts | Searchable, with census codes and local names |
   | Urban local bodies + their wards | Searchable (ward numbers left out: they are bare numbers). Wards listed by number only ("Ward No. 1") are named "<body> - Ward No. 1", with the listed form in `listed_as` |
   | Village → gram panchayat mapping | Kept on each village as `gram_panchayats`, not searchable: panchayat names mostly equal village names |
   | Blocks, panchayats, panchayat wards | Skipped: block names equal sub-district names, and panchayat wards are all "Ward No N" |

3. Run `python -m pytest tests/unit/classification/lgd`. There are two golden
   snapshots (`test_golden_matches.py`). `golden/lgd_matches.json` matches a
   fixed corpus within Delhi and Goa and must not change when a state is
   added. `golden/lgd_matches_all_states.json` matches it across every state,
   plus whole columns with Auto scope; it does change. Review its diff, then
   accept it with `LGD_GOLDEN_UPDATE=1`, add the state to
   `test_state_spot_checks.py`, and commit both with the new state.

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
