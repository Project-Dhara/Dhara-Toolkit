# NIC matching calibration set (v0)

A small labelled corpus for measuring NIC code matching. It is built around one
rule:

> **A suggestion must be at the most relevant hierarchical level the input
> supports.** If the value only supports a section or division, a subclass
> suggestion is wrong — even if it sits under the right branch.

That is why positives carry `expected_level` and why the grader fails both
**over-specific** (deeper than the input supports) and **under-specific**
(shallower than the input supports) suggestions.

It is deliberately small and hand-checkable. Expand it once the first sweep
shows which sections and subsets are weak.

## Files

| File | Rows | Purpose |
|---|---|---|
| `nic_positives.csv` | 345 | Activity strings with the code **and level** they should resolve to |
| `nic_negatives.csv` | 143 | Values that must not auto-fill (and mostly should not be suggested) |
| `sweep.py` | — | Runs the real matcher and prints level-aware accuracy + threshold curves |

No database and no embedding model are required. The script injects the
bundled concordances the same way `backend/tests/test_cross_standard_nic.py`
does.

## Schema

### `nic_positives.csv`

| Column | Meaning |
|---|---|
| `value` | Raw activity string as it would appear in a CSV |
| `standard` | `nic_2025` or `nic_2008` |
| `expected_code` | Code **at `expected_level`** — may be a section (`C`), division (`46`), group (`241`), class (`2410`) or subclass (`241003`) |
| `expected_level` | The level the wording actually supports |
| `acceptable_alternatives` | `\|`-separated other leaves at the same level (usually empty) |
| `outcome_required` | `code` (must surface the expected code at the expected level) or `needs_review` (must not auto-fill) |
| `subset` | `clean`, `paraphrase`, `abbrev`, `broad`, `multi_activity` |
| `split` | `calibrate` or `holdout` |
| `note` | Official node title (for auditing) |

`broad` is the level-critical subset: generic inputs such as `Manufacturing`,
`Food processing`, `Textile manufacturing`, `Retail`, `Plumbing`, `Restaurant`,
`Accounting services`. They should land on a section/division/group/class, not
on a leaf.

### `nic_negatives.csv`

| Column | Meaning |
|---|---|
| `value` | Raw string |
| `standard` | Standard it is tested against |
| `expectation` | `unmatched`, `needs_review`, or `not_an_industry` |
| `subset` | see below |
| `split` | `calibrate` or `holdout` |
| `note` | Why it must not match |

Negative subsets:

| Subset | What it contains | Failure mode being measured |
|---|---|---|
| `structural` | Demographics, dates, PIN codes, units, yes/no | Should never reach scoring |
| `confusable` | `General services`, `Business`, `Company`, `Industry`, … | Generic labels that look like activities but are not NIC nodes |
| `cross_vintage` | 2008 5-digit codes tested under 2025 (and vice versa) | Version confusion |
| `wrong_taxonomy` | NCO occupation titles (`Software Developer`, `Plumber`) | NIC/NCO bleed |
| `free_text` | Addresses, identifiers, informal descriptions | Free text that names no exact activity |
| `aggregate` | `Total`, `Grand total`, `All industries` | Row totals treated as codes |
| `local_language` | Kannada / Hindi activity names | Non-English input |
| `gibberish` | Legacy-encoded and random strings | Noise |

## How grading works

For each positive the matcher returns a `(level, code)`. The grader compares it
with `(expected_level, expected_code)`:

| Relation | Meaning | Result |
|---|---|---|
| `exact` | Same level, same code (or an accepted alternative) | pass |
| `over_specific` | Deeper code that descends from the expected node | **fail** |
| `under_specific` | Shallower code that is an ancestor of the expected node | **fail** |
| `wrong` | Different branch or sibling | fail |
| `none` | No code returned | fail |

Negatives are graded on the failure that matters: `auto_fill` (confident
nonsense) is always a hard failure. For `unmatched` rows, any returned code is
also reported as a soft failure, because that is the irrelevant suggestion the
UI shows.

## Labelling rules

1. **Codes are verified, phrases are authored.** Every `(level, code)` exists in
   the bundled hierarchy. `clean` rows are the official title; `paraphrase`,
   `abbrev` and `broad` rows are written by hand.
2. **Label at the level the wording supports, not the leaf you happen to know.**
   "Manufacture of basic iron and steel" supports the group/class, not a
   specific steel product.
3. **A miss is data, not always a bad label.** Some paraphrases are genuinely
   ambiguous between adjacent leaves. Do not "fix" the set by adding the code
   the matcher happened to return unless it is truly equivalent at the same
   level.
4. **Do not relabel to make the numbers look good.** A human should review
   misses and change a label only when the label was wrong.
5. **Split alternates within each (standard, subset).** Calibrate on
   `calibrate`, report on `holdout`; never tune on the whole file.

## Run

```bash
cd backend

# Full run, both standards. PYTHONHASHSEED=0 makes tie-breaking repeatable.
PYTHONHASHSEED=0 python tests/fixtures/nic_eval/sweep.py

# One standard / one split
PYTHONHASHSEED=0 python tests/fixtures/nic_eval/sweep.py --standard nic_2025 --split calibrate

# Per-row results + raw per-signal scores (for offline threshold sweeps)
PYTHONHASHSEED=0 python tests/fixtures/nic_eval/sweep.py --raw --dump /tmp/nic_eval.csv
```

`--raw` monkeypatches `nco_pipeline._score_pool` and records, for every scored
candidate: raw BM25, max-normalised BM25, lexical, semantic, fuzzy, and fused
score, for both the occupation and hierarchy pools. That is what you need to
calibrate an **absolute** floor instead of sweeping the max-normalised fusion
score.

## Baseline (first level-aware run, bundled data, no embedding model)

NIC 2025, 290 positives / 137 negatives:

| Positive subset | n | Level hit | Over-specific | Under-specific | Auto-fill |
|---|---|---|---|---|---|
| clean (official title) | 81 | 97.5% | 0% | 1.2% | 98.8% |
| paraphrase | 81 | 80.2% | 0% | 4.9% | 6.2% |
| abbrev | 81 | 66.7% | 3.7% | 13.6% | 1.2% |
| **broad** | **43** | **74.4%** | **20.9%** | **0%** | **48.8%** |
| multi_activity | 4 | 50.0% | 0% | 0% | 0% |
| **overall** | **290** | **80.0%** | **4.1%** | **5.5%** | **36.2%** |

NIC 2008, 55 positives / 6 negatives: level hit 70.9% overall (clean 100%,
paraphrase 72.2%, abbrev 38.9%), over-specific 3.6%, under-specific 3.6%.

| Negative subset | n | Auto-fill (hard fail) | Any code returned |
|---|---|---|---|
| structural | 40 | 0% | 45.0% |
| confusable | 44 | 0% | 68.2% |
| cross_vintage | 7 | 0% | 0% |
| wrong_taxonomy | 14 | 0% | 71.4% |
| free_text | 10 | 0% | 80.0% |
| aggregate | 8 | 0% | 37.5% |
| local_language | 7 | 0% | 0% |
| gibberish | 7 | 0% | 0% |
| **all negatives** | **137** | **0%** | **50.4%** |

### What this says

- **The level problem is real and measurable.** On the `broad` subset the
  matcher jumps to a finer level for **20.9%** of rows: `Food processing` →
  subclass `107904` instead of division `10`; `Textile manufacturing` →
  subclass `139399` instead of division `13`; `Restaurant` → `561099` instead
  of class `5610`; `Packaging` → `829200` instead of class `8292`;
  `Accounting services` → `692001` instead of class `6920`; `Retail` →
  `475101` instead of division `47`.
- **`Manufacturing` is now a positive**, expected at **section C**. It matches
  exactly, which is correct at that level; the earlier version of this set
  wrongly counted it as a negative.
- **The matcher almost never auto-fills true negatives (0%)**, but it still
  **suggests a code for ~50%** of them. That is the irrelevant information in
  the UI.
- A single score floor cannot fix either problem. From the sweep: floor `0.55`
  keeps 54% coverage but still suggests 6% of negatives; floor `0.95` cuts
  coverage to 33%. The fix has to be an absolute-evidence gate plus a
  level-of-evidence rule, not a higher cutoff on the fused score.

## In CI: the ratchet (`baseline.json`)

`tests/test_nic_eval_metrics.py` runs the matcher over this whole set in the
unit job (about a minute, no database) and enforces three rules:

1. no negative is ever auto-filled;
2. no positive is auto-filled with a wrong or wrong-level code, except the
   values listed under `known_wrong_auto_fills` (strict: fixing one fails until
   it is removed from the list);
3. level-correct suggestions never fall below `level_hit_min`.

Re-baselined Dec 2026 against current `staging` (NIC 2025: 225/289 level-correct;
NIC 2008: 37/55; 0 negatives auto-filled; 4 known wrong auto-fills, all
over/under-specific: `Education` → division 85 instead of section Q, `Real
estate activities` → 68 instead of M, `Manufacture of basic iron and steel` →
class 2410 instead of group 241, `Opencast mining of hard coal` → class 0510
instead of subclass 051001). When the matcher improves, raise the numbers in
the same PR.

`tests/integration/test_e2e_nic_to_catalogue.py` uploads the `holdout` rows as
a CSV and checks the Suggest outcome survives to the catalogue.

Note: `sweep.py` now loads concordances through the app's own
`parse_concordance_csv`, so offline rows have the shape the database loader
stores. (It previously read columns that do not exist and matched against 0
leaves.) Two pairs of positives differ only by letter case (`Security guard
services` / `security guard services`, `Accounting services` / `accounting
services`); Classify merges such values, so they count once in the e2e test.

## Known gaps (v0)

- `acceptable_alternatives` are matched by code only; if an alternative is at a
  different level it will not be accepted.
- No NIC vintage other than 2008/2025.
- No per-section stratification in the report yet; add it once the set grows.
- `cross_vintage` negatives are codes only (no code+title combinations).
- Local-language negatives are short; a real corpus needs longer, noisier
  strings and legacy encodings.
