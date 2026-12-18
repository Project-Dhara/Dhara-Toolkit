/**
 * Node-runnable Suggest session store checks.
 * Run: node src/lib/suggestSession.test.mjs  (from frontend/)
 */
import assert from 'node:assert/strict'
import {
  beginSuggest,
  catalogueIdentityFromStandard,
  clearSuggestPicks,
  clearSuggestWorkspace,
  completeSuggest,
  discardSuggestColumn,
  dropStaleCatalogueMatches,
  setSuggestMatches,
  updateSuggestProgress,
  getSuggestEpoch,
  getSuggestSnapshot,
  overlaySuggestSession,
  resetSuggestSessionMemory,
  restoreSuggestSessionFromStorage,
  scopeKey,
  setLiveSuggestScope,
  setSuggestModal,
  setSuggestPicks,
  SUGGEST_SESSION_KEY,
} from './suggestSession.js'

const mem = new Map()
let quotaFail = false
globalThis.window = globalThis
globalThis.sessionStorage = {
  getItem: (k) => (mem.has(k) ? mem.get(k) : null),
  setItem: (k, v) => {
    if (quotaFail) throw new Error('quota')
    mem.set(k, String(v))
  },
  removeItem: (k) => { mem.delete(k) },
  key: (i) => Array.from(mem.keys())[i] || null,
  get length() { return mem.size },
}

const nic2008 = {
  id: 4,
  config_key: 'nic_2008',
  content_hash: 'aaa',
  row_count: 1301,
  activation_blocked: false,
}
const nic2025 = {
  id: 5,
  config_key: 'nic_2025',
  content_hash: 'bbb',
  row_count: 1886,
  activation_blocked: false,
}

function reset() {
  quotaFail = false
  mem.clear()
  clearSuggestWorkspace()
  resetSuggestSessionMemory()
  mem.clear()
}

reset()
assert.equal(scopeKey(['b', 'a']), scopeKey(['a', 'b']))

const first = beginSuggest({
  metadataIds: ['A'],
  column: 'Industry',
  standard: nic2008,
})
const secondOther = beginSuggest({
  metadataIds: ['A'],
  column: 'Occupation',
  standard: nic2008,
})
assert.equal(completeSuggest(first, { matches: { wheat: { code: '01111' } } }), true)
assert.deepEqual(getSuggestSnapshot(['A']).columns.Industry.matches, { wheat: { code: '01111' } })
assert.equal(getSuggestSnapshot(['A']).columns.Occupation.generation, secondOther.generation)

setSuggestPicks(['A'], 'Industry', { wheat: { code: '01111', title: 'Wheat' } })
assert.equal(completeSuggest(secondOther, { matches: { nurse: { code: '2221' } } }), true)
setSuggestPicks(['A'], 'Occupation', { nurse: { code: '2221' } })

const newer = beginSuggest({
  metadataIds: ['A'],
  column: 'Industry',
  standard: nic2008,
})
const reloading = getSuggestSnapshot(['A']).columns.Industry
assert.equal(newer.generation, first.generation + 1)
assert.equal(reloading.generation, newer.generation)
assert.equal(reloading.loading, true)
assert.equal(reloading.stage, 'queued')
assert.equal(reloading.matches, null)
assert.deepEqual(reloading.picks, {})
assert.equal(reloading.retrievalMode, '')
assert.equal(getSuggestSnapshot(['A']).columns.Occupation.matches.nurse.code, '2221')
assert.equal(getSuggestSnapshot(['A']).columns.Occupation.picks.nurse.code, '2221')

assert.equal(updateSuggestProgress(first, { stage: 'matching', loading: true }), false)
assert.equal(updateSuggestProgress(first, { stage: 'loading_model' }), false)
assert.equal(completeSuggest(first, { error: 'old failure' }), false)
assert.equal(completeSuggest(first, { matches: { wheat: { code: 'OLD' } } }), false)
assert.equal(setSuggestMatches(['A'], 'Industry', { wheat: { code: 'OLD' } }, 'semantic', first.generation), false)
const stillReloading = getSuggestSnapshot(['A']).columns.Industry
assert.equal(stillReloading.loading, true)
assert.equal(stillReloading.stage, 'queued')
assert.equal(stillReloading.error, '')
assert.equal(stillReloading.matches, null)

assert.equal(completeSuggest(newer, { matches: { wheat: { code: '01111' } } }), true)
assert.equal(getSuggestSnapshot(['A']).columns.Industry.matches.wheat.code, '01111')

setSuggestModal(['A'], { open: true, targetColumn: 'Industry' })
setSuggestPicks(['A'], 'Industry', { wheat: { code: '01111', title: 'Wheat' } })
const persisted = sessionStorage.getItem(SUGGEST_SESSION_KEY)
assert.ok(persisted)
resetSuggestSessionMemory()
restoreSuggestSessionFromStorage()
const restored = getSuggestSnapshot(['A'])
assert.equal(restored.modalOpen, true)
assert.equal(restored.targetColumn, 'Industry')
assert.equal(restored.columns.Industry.matches.wheat.code, '01111')
assert.equal(restored.columns.Industry.picks.wheat.code, '01111')

const captureA = beginSuggest({
  metadataIds: ['dataset-a'],
  column: 'Industry',
  standard: nic2008,
})
setLiveSuggestScope(['dataset-b'])
assert.equal(completeSuggest(captureA, { matches: { rice: { code: '0112' } } }), true)
assert.equal(getSuggestSnapshot(['dataset-a']).columns.Industry.matches.rice.code, '0112')
assert.equal(getSuggestSnapshot(['dataset-b']).columns.Industry, undefined)

beginSuggest({ metadataIds: ['A'], column: 'Industry', standard: nic2008 })
completeSuggest(
  { ...getSuggestSnapshot(['A']).columns.Industry, epoch: getSuggestEpoch(), metadataIds: ['A'], column: 'Industry', generation: getSuggestSnapshot(['A']).columns.Industry.generation },
  { matches: { wheat: { code: '01111' } } },
)
setSuggestPicks(['A'], 'Industry', { wheat: { code: '01111' } })
dropStaleCatalogueMatches(['A'], [{ ...nic2008, content_hash: 'changed' }], { Industry: 4 })
assert.equal(getSuggestSnapshot(['A']).columns.Industry.matches, null)
assert.deepEqual(getSuggestSnapshot(['A']).columns.Industry.picks, {})

const overlay = overlaySuggestSession({
  ncoMatchesByCol: {},
  columnCodes: { Industry: [{ value: 'wheat', code: '01111' }] },
  columnStandardId: { Industry: 4 },
}, ['A'], [nic2008])
assert.equal(overlay.picksByCol.Industry?.wheat, undefined)

const late = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard: nic2025 })
const beforeEpoch = getSuggestEpoch()
clearSuggestWorkspace()
assert.ok(getSuggestEpoch() > beforeEpoch)
assert.equal(sessionStorage.getItem(SUGGEST_SESSION_KEY), null)
assert.equal(completeSuggest(late, { matches: { wheat: { code: 'late' } } }), false)
assert.equal(getSuggestSnapshot(['A']).columns.Industry, undefined)

reset()
quotaFail = true
const quotaCapture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard: nic2008 })
assert.equal(completeSuggest(quotaCapture, { matches: { wheat: { code: '01111' } } }), true)
assert.equal(getSuggestSnapshot(['A']).columns.Industry.matches.wheat.code, '01111')

clearSuggestPicks(['A'], 'Industry')
assert.equal(catalogueIdentityFromStandard(nic2008).contentHash, 'aaa')

// Mount before the standards list loads: restored results and picks survive.
reset()
{
  const cap = beginSuggest({ metadataIds: ['M'], column: 'Industry', standard: nic2008 })
  completeSuggest(cap, { matches: { wheat: { code: '01111' } } })
  setSuggestPicks(['M'], 'Industry', { wheat: { code: '01111' } })
  const early = overlaySuggestSession({
    ncoMatchesByCol: {},
    columnCodes: {},
    columnStandardId: { Industry: nic2008.id },
  }, ['M'], null)
  assert.equal(early.ncoMatchesByCol.Industry.wheat.code, '01111')
  assert.equal(early.picksByCol.Industry.wheat.code, '01111')
  assert.equal(early.modalOpen, true)
  // Once standards load, the identity check still runs.
  dropStaleCatalogueMatches(['M'], [{ ...nic2008, content_hash: 'changed' }], { Industry: nic2008.id })
  assert.equal(getSuggestSnapshot(['M']).columns.Industry.matches, null)
}

// Switching a column's catalogue discards its run; a late result is ignored.
reset()
{
  const cap = beginSuggest({ metadataIds: ['S'], column: 'Industry', standard: nic2008 })
  assert.equal(discardSuggestColumn(['S'], 'Industry', { fetchImpl: async () => ({}) }), true)
  const col = getSuggestSnapshot(['S']).columns.Industry
  assert.equal(col.matches, null)
  assert.equal(col.loading, false)
  assert.equal(getSuggestSnapshot(['S']).modalOpen, false)
  assert.equal(completeSuggest(cap, { matches: { wheat: { code: 'stale' } } }), false)
  assert.equal(getSuggestSnapshot(['S']).columns.Industry.matches, null)
}

console.log('suggestSession.test.mjs ok')
