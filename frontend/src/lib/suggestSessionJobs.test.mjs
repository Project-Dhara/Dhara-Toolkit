/**
 * Stage 6: store-owned Docker POST and desktop poller.
 * Run: node --experimental-detect-module src/lib/suggestSessionJobs.test.mjs
 */
import assert from 'node:assert/strict'
import {
  beginSuggest,
  clearSuggestWorkspace,
  ensurePoll,
  getDockerInflight,
  getPoller,
  getSuggestSnapshot,
  listDockerInflight,
  resetSuggestSessionMemory,
  setSuggestPollInterval,
  startDockerSuggest,
  subscribeSuggestSession,
} from './suggestSession.js'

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

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function reset() {
  mem.clear()
  clearSuggestWorkspace()
  resetSuggestSessionMemory()
  mem.clear()
  setSuggestPollInterval(20)
}

reset()

// Navigate away after Suggest completes: matches and modal stay in the store.
{
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  const unsub = subscribeSuggestSession(() => {})
  await startDockerSuggest(capture, {
    url: '/api/catalogue/match-nco',
    init: { method: 'POST' },
  }, {
    fetchImpl: async () => jsonResponse({ matches: { wheat: { code: '01111' } }, retrieval_mode: 'semantic' }),
  })
  unsub()
  const snap = getSuggestSnapshot(['A'])
  assert.equal(snap.modalOpen, true)
  assert.equal(snap.targetColumn, 'Industry')
  assert.equal(snap.columns.Industry.matches.wheat.code, '01111')
  assert.equal(snap.columns.Industry.loading, false)
}

reset()

// Navigate away mid-Suggest: promise stays after unsubscribe and completion lands.
{
  let resolveFetch
  const fetchImpl = () => new Promise((resolve) => { resolveFetch = resolve })
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  const unsub = subscribeSuggestSession(() => {})
  const pending = startDockerSuggest(capture, {
    url: '/api/catalogue/match-nco',
    init: { method: 'POST' },
  }, { fetchImpl })
  assert.ok(getDockerInflight(capture))
  unsub()
  assert.ok(getDockerInflight(capture))
  assert.equal(listDockerInflight().length, 1)
  const again = startDockerSuggest(capture, {
    url: '/api/catalogue/match-nco',
    init: { method: 'POST' },
  }, { fetchImpl })
  assert.equal(again, pending)
  await Promise.resolve()
  resolveFetch(jsonResponse({ matches: { rice: { code: '01112' } } }))
  await pending
  assert.equal(getSuggestSnapshot(['A']).columns.Industry.matches.rice.code, '01112')
  assert.equal(getDockerInflight(capture), null)
}

reset()

// Desktop poller: remount/ensurePoll does not start a second timer.
{
  let polls = 0
  const fetchImpl = async () => {
    polls += 1
    return jsonResponse({ status: 'running', stage: 'matching' })
  }
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  ensurePoll('job-1', capture, { fetchImpl })
  const first = getPoller('job-1')
  ensurePoll('job-1', capture, { fetchImpl })
  assert.equal(getPoller('job-1'), first)
  await new Promise((r) => setTimeout(r, 50))
  assert.ok(polls >= 1)
  const unsub = subscribeSuggestSession(() => {})
  unsub()
  assert.ok(getPoller('job-1'))
}

reset()

// Expired / 404 job returns to idle, not a spinner.
{
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  ensurePoll('missing', capture, {
    fetchImpl: async () => jsonResponse({}, 404),
  })
  await new Promise((r) => setTimeout(r, 30))
  const col = getSuggestSnapshot(['A']).columns.Industry
  assert.equal(col.loading, false)
  assert.equal(col.jobId, '')
  assert.equal(getPoller('missing'), null)
}

reset()

// Logout epoch drops a late Docker completion and stops the poller.
{
  let resolveFetch
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  const pending = startDockerSuggest(capture, {
    url: '/api/catalogue/match-nco',
    init: { method: 'POST' },
  }, {
    fetchImpl: () => new Promise((resolve) => { resolveFetch = resolve }),
  })
  ensurePoll('job-late', capture, {
    fetchImpl: async () => jsonResponse({ status: 'running' }),
  })
  clearSuggestWorkspace()
  assert.equal(getPoller('job-late'), null)
  await Promise.resolve()
  resolveFetch(jsonResponse({ matches: { wheat: { code: 'late' } } }))
  await pending
  assert.equal(getSuggestSnapshot(['A']).columns.Industry, undefined)
}

reset()

// A newer Suggest ignores the previous Docker completion, including stage and error.
{
  let resolveFirst
  const first = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  const pending = startDockerSuggest(first, {
    url: '/api/catalogue/match-nco',
    init: { method: 'POST' },
  }, {
    fetchImpl: () => new Promise((resolve) => { resolveFirst = resolve }),
  })
  const newer = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  await Promise.resolve()
  resolveFirst(jsonResponse({ matches: { wheat: { code: 'OLD' } }, retrieval_mode: 'semantic' }))
  const late = await pending
  assert.equal(late.ok, true)
  const col = getSuggestSnapshot(['A']).columns.Industry
  assert.equal(newer.generation, first.generation + 1)
  assert.equal(col.generation, newer.generation)
  assert.equal(col.loading, true)
  assert.equal(col.stage, 'queued')
  assert.equal(col.error, '')
  assert.equal(col.matches, null)
}

reset()
console.log('suggestSessionJobs.test.mjs ok')

reset()

// Desktop Suggest: the first poll carries the same bearer token as the POST.
{
  const calls = []
  const fetchImpl = async (url, init = {}) => {
    calls.push({ url, init })
    if ((init.method || 'GET') === 'POST') {
      return jsonResponse({ job_id: 'job-auth', attach_token: 't', status: 'queued', max_wait_sec: 600 })
    }
    return jsonResponse({ status: 'done', matches: { wheat: { code: '01111' } } })
  }
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  await startDockerSuggest(capture, {
    url: '/api/catalogue/match-nco',
    init: { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer abc' } },
  }, { fetchImpl })
  await new Promise((r) => setTimeout(r, 50))
  const polls = calls.filter((c) => c.url.startsWith('/api/catalogue/match-nco/job-auth'))
  assert.ok(polls.length >= 1)
  assert.equal(polls[0].init.headers.Authorization, 'Bearer abc')
  assert.equal(polls[0].init.method, undefined)
  assert.equal(getSuggestSnapshot(['A']).columns.Industry.matches.wheat.code, '01111')
}

reset()

// Unclaimed job: polling stops after the wait window and the queued job is cancelled.
{
  const calls = []
  const fetchImpl = async (url, init = {}) => {
    calls.push({ url, method: init.method || 'GET', init })
    return jsonResponse({ status: 'queued', worker_message: "processing service isn't running" })
  }
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  ensurePoll('job-orphan', capture, {
    fetchImpl,
    attachToken: 'tok',
    authInit: { headers: { Authorization: 'Bearer abc' } },
    unclaimedWaitSec: 0.08,
  })
  await new Promise((r) => setTimeout(r, 250))
  assert.equal(getPoller('job-orphan'), null)
  const col = getSuggestSnapshot(['A']).columns.Industry
  assert.equal(col.loading, false)
  assert.match(col.error, /No processing service picked up/)
  const del = calls.find((c) => c.method === 'DELETE')
  assert.ok(del, 'queued job is cancelled')
  assert.match(del.url, /attach_token=tok/)
  assert.equal(del.init.headers.Authorization, 'Bearer abc')
  const pollsAtStop = calls.filter((c) => c.method === 'GET').length
  await new Promise((r) => setTimeout(r, 100))
  assert.equal(calls.filter((c) => c.method === 'GET').length, pollsAtStop)
}

reset()

// Docker async Suggest: poll a job_id and surface a semantic-unavailable error.
{
  const fetchImpl = async (url, init = {}) => {
    if ((init.method || 'GET') === 'POST') {
      return jsonResponse({ job_id: 'job-semantic', attach_token: 't', status: 'queued', max_wait_sec: 600 })
    }
    return jsonResponse({
      status: 'error',
      error: 'Semantic classification matching is unavailable because the embedding model did not load. Check server logs for details.',
    })
  }
  const capture = beginSuggest({ metadataIds: ['A'], column: 'Industry', standard })
  await startDockerSuggest(capture, {
    url: '/api/catalogue/match-nco',
    init: { method: 'POST' },
  }, { fetchImpl })
  await new Promise((r) => setTimeout(r, 50))
  const col = getSuggestSnapshot(['A']).columns.Industry
  assert.equal(col.loading, false)
  assert.equal(col.matches, null)
  assert.match(col.error, /embedding model did not load/)
}

reset()
