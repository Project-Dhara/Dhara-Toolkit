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
  collapseEquivalentColumns,
  columnOffersClassificationSuggest,
  columnOffersClassifyChip,
  columnOffersLgdSuggest,
  isIndustryColumn,
  isIndustryDisplayColumn,
  isOccupationColumn,
  lgdFlagsFromNameHits,
  isStandardCode,
  mergeCodeLists,
  officialClassificationSource,
  resolveSuggestStandardForSave,
  stampSuggestStandard,
  standardsForSuggestPicker,
  winningSuggestStandard,
} from './classifyColumns.js'

const here = dirname(fileURLToPath(import.meta.url))
const fixture = JSON.parse(readFileSync(
  resolve(here, '../../../backend/tests/fixtures/classification/classify_header_rules.json'),
  'utf8',
))

// Shared header rules (same fixture as the backend pytest).
for (const c of fixture.cases) {
  assert.equal(isIndustryDisplayColumn(c.header), c.industry_display, `industry_display: ${c.header}`)
  assert.equal(isOccupationColumn(c.header), c.occupation, `occupation: ${c.header}`)
}

// isIndustryColumn remains a header helper; Suggest availability now follows flags.
assert.equal(isIndustryColumn('Industry'), true)
assert.equal(isIndustryColumn('Economic activity'), true)
assert.equal(isIndustryColumn('Activity'), true)
assert.equal(isIndustryColumn('NIC code description'), true)

const codes = (...values) => values.map((value) => ({ code: '', value, definition: '' }))

// Industry header with zero hits is hidden; no auto-selected standard.
const industry = { name: 'Industry', codes: codes('Food', 'Paper'), matchable: false, suggest_candidates: [], best_hits: 0 }
assert.equal(columnOffersClassifyChip(industry), false)
assert.equal(columnOffersClassificationSuggest(industry.name, industry), false)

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
// Missing flags hide the chip. Header names are not a keep shortcut.
assert.equal(columnOffersClassifyChip({ name: 'Sex', codes: codes('M', 'F'), matchable: false, suggest_candidates: [] }), false)
assert.equal(columnOffersClassifyChip({ name: 'Occupation', codes: codes('Clerk', 'Driver'), matchable: false, suggest_candidates: [] }), false)
assert.equal(columnOffersClassifyChip({ name: 'Occupation', codes: codes('Clerk', 'Driver') }), false)
assert.equal(columnOffersClassifyChip({ name: 'Territory', codes: codes('Delhi', 'Kerala') }), false)
const territory = { name: 'Territory', codes: codes('Delhi', 'Kerala'), lgd_matchable: true, matchable: false, suggest_candidates: [], best_hits: 0 }
assert.equal(columnOffersClassifyChip(territory), true)
assert.equal(columnOffersLgdSuggest(territory), true)
// In-session value replace does not drop the loaded flags.
assert.equal(columnOffersClassifyChip({ ...territory, codes: codes('A', 'B', 'C') }), true)
assert.equal(columnOffersLgdSuggest({ ...territory, codes: codes('A', 'B', 'C') }), true)
assert.equal(columnOffersLgdSuggest({ name: 'Territory', codes: codes('Delhi', 'Kerala') }), false)
assert.deepEqual(
  lgdFlagsFromNameHits(['West', 'East', 'west'], { west: true, east: true }),
  { lgd_matchable: true, lgd_hits: 2, lgd_hit_rate: 1 },
)
assert.equal(lgdFlagsFromNameHits(['West'], { west: true }).lgd_matchable, false)
assert.equal(
  collapseEquivalentColumns([
    { name: 'Territory', codes: codes('Delhi', 'Kerala'), lgd_matchable: true },
  ])[0].lgd_matchable,
  true,
)
assert.equal(
  collapseEquivalentColumns([
    { name: 'Territory', codes: codes('Delhi', 'Kerala') },
  ]).length,
  0,
)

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
assert.deepEqual(
  cloneCodeRows([{ code: '2111.0100', value: 'Physicist', definition: 'Physicist, General', suggest_standard: 'nco_2015' }]),
  [{ code: '2111.0100', value: 'Physicist', definition: 'Physicist, General', suggest_standard: 'nco_2015' }],
)
assert.deepEqual(
  cloneCodeRows([{ code: 'asd', value: 'A', definition: 'd', suggest_standard: 'not-a-standard' }]),
  [{ code: 'asd', value: 'A', definition: 'd' }],
)
assert.equal(
  mergeCodeLists([
    [{ code: '1', value: 'A', definition: 'd' }],
    [{ code: '1', value: 'A', definition: 'd', suggest_standard: 'nic_2008' }],
  ])[0].suggest_standard,
  'nic_2008',
)

const occupationRows = [{ code: '2111.0100', value: 'Physicist', definition: 'Physicist, General' }]
assert.equal(resolveSuggestStandardForSave({
  rows: occupationRows,
  savedRows: occupationRows,
  lastSuggestMarker: '',
}), '')
assert.equal(resolveSuggestStandardForSave({
  rows: [{ ...occupationRows[0], code: '2111.0100' }],
  savedRows: [{ code: '', value: 'Physicist', definition: '' }],
  lastSuggestMarker: '',
}), 'manual')
assert.equal(resolveSuggestStandardForSave({
  rows: [{ ...occupationRows[0], definition: 'Edited' }],
  savedRows: [{ ...occupationRows[0], suggest_standard: 'nco_2015' }],
  lastSuggestMarker: '',
}), 'nco_2015')
assert.equal(resolveSuggestStandardForSave({
  rows: occupationRows,
  savedRows: [{ ...occupationRows[0], suggest_standard: 'nic_2008' }],
  lastSuggestMarker: 'nic_2025',
}), 'nic_2025')
assert.equal(resolveSuggestStandardForSave({
  rows: [{ ...occupationRows[0], suggest_standard: 'manual' }],
  savedRows: [{ ...occupationRows[0], suggest_standard: 'lgd' }],
  lastSuggestMarker: '',
}), 'lgd')
assert.deepEqual(
  stampSuggestStandard(
    [
      { code: '9', value: 'West', definition: 'West' },
      { code: '78', value: 'East', definition: 'East' },
    ],
    'lgd',
  ).map((row) => row.suggest_standard),
  ['lgd', 'lgd'],
)
assert.equal(winningSuggestStandard([
  { suggest_standard: 'manual' },
  { suggest_standard: 'nco_2015' },
]), 'nco_2015')
assert.equal(winningSuggestStandard([
  { suggest_standard: 'nic_2008' },
  { suggest_standard: 'nic_2025' },
]), 'nic_2008')
assert.equal(winningSuggestStandard([
  { suggest_standard: 'manual' },
  { suggest_standard: 'manual' },
  { suggest_standard: 'nco_2015' },
]), 'manual')
assert.equal(winningSuggestStandard([
  { suggest_standard: 'bogus' },
  { suggest_standard: 'manual' },
]), 'manual')

// Standard codes: every NCO shape accepted before, plus NIC subclass/section.
for (const code of ['1', '21', '721', '7212', '7212.0100', '01111', '011101', 'A', 'U', 'V']) {
  assert.equal(isStandardCode(code), true, code)
}
for (const code of ['', '-', '—', '0111111', 'W', 'a', 'AB', '12a', 'Growing of wheat', '01111.5']) {
  assert.equal(isStandardCode(code), false, code)
}

assert.equal(
  officialClassificationSource({ configKey: 'nic_2008' })?.href,
  'https://www.mospi.gov.in/uploads/documents/publicDocuments/1760616645687-nic_2008_17apr09.pdf',
)
assert.equal(
  officialClassificationSource({ configKey: 'nic_2025', name: 'NIC 2008' })?.href,
  'https://www.mospi.gov.in/uploads/publications_reports/publications_reports1763457214315_c3e5d4f3-8e25-4775-85e3-ad42d571652f_NIC_2025_Final.pdf',
)
assert.equal(officialClassificationSource({ name: 'NCO 2015' })?.key, 'nco_2015')
assert.equal(officialClassificationSource({ configKey: 'lgd' })?.href, 'https://lgdirectory.gov.in/')
assert.equal(officialClassificationSource({ configKey: 'custom_list', name: 'NIC 2008' }), null)
assert.equal(officialClassificationSource({ name: 'My uploaded list' }), null)
// Every bundled list names its publisher and the version Dhara uses (#115).
for (const key of ['nic_2008', 'nic_2025', 'nco_2015', 'lgd']) {
  const src = officialClassificationSource({ configKey: key })
  assert.ok(src.publisher, `${key} has a publisher`)
  assert.ok(src.version, `${key} has a version`)
}
assert.equal(officialClassificationSource({ configKey: 'nic_2025' }).version, '2025 edition')

console.log('classifyColumns.test.mjs: ok')
