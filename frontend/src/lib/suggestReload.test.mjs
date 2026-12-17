/**
 * Classify match sync and Suggest waiting view.
 * Run: node src/lib/suggestReload.test.mjs  (from frontend/)
 */
import assert from 'node:assert/strict'
import {
  beginSuggest,
  clearSuggestWorkspace,
  completeSuggest,
  getSuggestSnapshot,
  resetSuggestSessionMemory,
} from './suggestSession.js'
import {
  suggestCaptureIsCurrent,
  suggestWaitingCopy,
  suggestWaitingVisible,
  syncColumnMatches,
} from './suggestReload.js'

const mem = new Map()
globalThis.window = globalThis
globalThis.sessionStorage = {
  getItem: (k) => (mem.has(k) ? mem.get(k) : null),
  setItem: (k, v) => { mem.set(k, String(v)) },
  removeItem: (k) => { mem.delete(k) },
  key: (i) => Array.from(mem.keys())[i] || null,
  get length() { return mem.size },
}

const standard = {
  id: 4,
  config_key: 'nic_2008',
  content_hash: 'aaa',
  row_count: 1301,
}

mem.clear()
clearSuggestWorkspace()
resetSuggestSessionMemory()
mem.clear()

const industry = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
assert.equal(completeSuggest(industry, { matches: { wheat: { code: '01111' } } }), true)
const occupation = beginSuggest({ metadataIds: ['A'], column: 'Occupation', standard })
assert.equal(completeSuggest(occupation, { matches: { nurse: { code: '2221' } } }), true)

let ncoMatchesByCol = {
  Industry: { wheat: { code: '01111' } },
  Occupation: { nurse: { code: '2221' } },
}

const newer = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
const state = getSuggestSnapshot(['A']).columns.Industry
assert.equal(state.loading, true)
assert.equal(state.matches, null)
assert.equal(suggestCaptureIsCurrent(industry, state), false)
assert.equal(suggestCaptureIsCurrent(newer, state), true)

// Before beginSuggest, Classify treats the start as loading with no matches.
ncoMatchesByCol = syncColumnMatches(ncoMatchesByCol, 'Industry', { loading: true, matches: null })
assert.equal(ncoMatchesByCol.Industry, undefined)
assert.equal(ncoMatchesByCol.Occupation.nurse.code, '2221')

ncoMatchesByCol = syncColumnMatches(ncoMatchesByCol, 'Industry', state)
assert.equal(ncoMatchesByCol.Industry, undefined)
assert.equal(ncoMatchesByCol.Occupation.nurse.code, '2221')

assert.equal(suggestWaitingVisible(state.loading), true)
assert.equal(suggestWaitingCopy(state.stage, state.progress), 'Waiting to start…')
assert.equal(suggestWaitingCopy('loading_model'), 'Getting ready…')
assert.equal(suggestWaitingCopy('preparing_index'), 'Preparing suggestions…')
assert.equal(suggestWaitingCopy('matching', { done: 3, total: 12 }), 'Finding codes… 3 of 12')
assert.equal(suggestWaitingCopy('matching'), 'Finding codes…')
assert.equal(suggestWaitingCopy(''), 'Finding codes…')

// The waiting view replaces the result table while the new Suggest is loading.
const showWaiting = suggestWaitingVisible(true)
const showResultTable = Boolean(ncoMatchesByCol.Industry) && !showWaiting
assert.equal(showWaiting, true)
assert.equal(showResultTable, false)

console.log('suggestReload.test.mjs ok')
