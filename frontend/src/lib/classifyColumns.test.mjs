/**
 * Node-runnable unit checks for Classify column display / Suggest rules.
 * Run: node --experimental-detect-module src/lib/classifyColumns.test.mjs  (from frontend/)
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  cloneCodeRows,
  columnOffersClassificationSuggest,
  columnOffersClassifyChip,
  isIndustryColumn,
  isIndustryDisplayColumn,
  isOccupationColumn,
  isStandardCode,
  standardsForSuggestPicker,
} from './classifyColumns.js'

const here = dirname(fileURLToPath(import.meta.url))
const fixture = JSON.parse(readFileSync(
  resolve(here, '../../../backend/tests/fixtures/classify_header_rules.json'),
  'utf8',
))

// Shared header rules (same fixture as the backend pytest).
for (const c of fixture.cases) {
  assert.equal(isIndustryDisplayColumn(c.header), c.industry_display, `industry_display: ${c.header}`)
  assert.equal(isOccupationColumn(c.header), c.occupation, `occupation: ${c.header}`)
}

// isIndustryColumn (Suggest availability) is unchanged for these headers.
assert.equal(isIndustryColumn('Industry'), true)
assert.equal(isIndustryColumn('Economic activity'), true)
assert.equal(isIndustryColumn('Activity'), true)
assert.equal(isIndustryColumn('NIC code description'), true)

const codes = (...values) => values.map((value) => ({ code: '', value, definition: '' }))

// Industry header with zero hits is displayed; no auto-selected standard.
const industry = { name: 'Industry', codes: codes('Food', 'Paper'), matchable: false, suggest_candidates: [], best_hits: 0 }
assert.equal(columnOffersClassifyChip(industry), true)

// Partial-hit Description column: displayed; Suggest only via partial_candidates.
const description = {
  name: 'Description',
  codes: codes('Food Products', 'Textiles products', 'Paper & Paper products'),
  matchable: false,
  suggest_candidates: [],
  best_hits: 1,
  best_hit_rate: 0.33,
  partial_candidates: [{ standard_id: 'nic_2008', name: 'NIC 2008', hits: 1, attempted: 3, hit_rate: 0.33 }],
}
assert.equal(columnOffersClassifyChip(description), true)
assert.equal(columnOffersClassificationSuggest(description.name, description), true)
assert.equal(description.matchable, false)
assert.equal(
  columnOffersClassificationSuggest('Description', { ...description, partial_candidates: [] }),
  false,
  'without partial_candidates the column has no Suggest path',
)

// Economic activity: no name shortcut; displayed only via value matching.
const econNoHits = { name: 'Economic activity', codes: codes('A', 'B'), matchable: false, suggest_candidates: [], best_hits: 0, partial_candidates: [] }
const genericNoHits = { ...econNoHits, name: 'Category' }
assert.equal(columnOffersClassifyChip(econNoHits), columnOffersClassifyChip(genericNoHits))
assert.equal(columnOffersClassifyChip(econNoHits), false)
const econMatches = { ...econNoHits, matchable: true, suggest_candidates: [{ standard_id: 'nic_2008' }] }
assert.equal(columnOffersClassifyChip(econMatches), true)

// Non-matchable Sex / Age are still dropped.
const sex = { name: 'Sex', codes: codes('Male', 'Female'), matchable: false, suggest_candidates: [], best_hits: 0, partial_candidates: [] }
const age = { name: 'Age group', codes: codes('0-4', '5-9'), matchable: false, suggest_candidates: [], best_hits: 0, partial_candidates: [] }
assert.equal(columnOffersClassifyChip(sex), false)
assert.equal(columnOffersClassifyChip(age), false)
// Payloads without the new probe fields behave as before.
assert.equal(columnOffersClassifyChip({ name: 'Sex', codes: codes('M', 'F'), matchable: false, suggest_candidates: [] }), false)
assert.equal(columnOffersClassifyChip({ name: 'Occupation', codes: codes('Clerk', 'Driver'), matchable: false, suggest_candidates: [] }), true)

// Picker: occupation columns still get every catalogue (earlier fix).
const usable = [
  { id: 1, name: 'NCO 2015', config_key: 'nco_2015' },
  { id: 2, name: 'NIC 2008', config_key: 'nic_2008' },
]
assert.deepEqual(
  standardsForSuggestPicker({ name: "Mother's occupation", suggest_candidates: [{ standard_id: 'nco_2015' }] }, usable),
  usable,
)
// Qualifying probe winners narrow the picker as before.
assert.deepEqual(
  standardsForSuggestPicker({ name: 'Activity', suggest_candidates: [{ standard_id: 'nic_2008' }] }, usable).map((s) => s.id),
  [2],
)
// No winners and no partial hits → full list, unchanged objects.
assert.equal(standardsForSuggestPicker({ name: 'Category', suggest_candidates: [] }, usable), usable)
// Weak-match standards are labelled in the picker; the list is not narrowed.
const weak = standardsForSuggestPicker(description, usable)
assert.deepEqual(weak.map((s) => s.id), [1, 2])
assert.equal(weak[1].weak_match, true)
assert.equal(Boolean(weak[0].weak_match), false)

// Reconcile bookkeeping survives cloning; plain rows are unchanged.
assert.deepEqual(cloneCodeRows([{ code: '1', value: 'A', definition: 'd' }]), [{ code: '1', value: 'A', definition: 'd' }])
assert.deepEqual(
  cloneCodeRows([{ code: '32', value: 'Other manufacturing', definition: 'x', origin: 'steward', in_current_data: false }]),
  [{ code: '32', value: 'Other manufacturing', definition: 'x', origin: 'steward', in_current_data: false }],
)

// Standard codes: every NCO shape accepted before, plus NIC subclass/section.
for (const code of ['1', '21', '721', '7212', '7212.0100', '01111', '011101', 'A', 'U', 'V']) {
  assert.equal(isStandardCode(code), true, code)
}
for (const code of ['', '-', '—', '0111111', 'W', 'a', 'AB', '12a', 'Growing of wheat', '01111.5']) {
  assert.equal(isStandardCode(code), false, code)
}

console.log('classifyColumns.test.mjs: ok')
