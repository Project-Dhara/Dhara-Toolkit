/**
 * React-free Suggest session store.
 *
 * Client-only. Server render and the first server pass see an empty in-memory
 * snapshot. Completions write only into the metadata-ID scope captured when
 * that Suggest started.
 */
'use client'

export const SUGGEST_SESSION_KEY = 'dhara_suggest_session_v1'
export const NCO_JOB_PREFIX = 'dhara:nco-job:'

const listeners = new Set()

let epoch = 0
let liveScope = ''
let sessions = {}
let hydrated = false

function canUseDom() {
  return typeof window !== 'undefined'
}

function canUseSession() {
  try {
    return canUseDom() && typeof sessionStorage !== 'undefined'
  } catch {
    return false
  }
}

export function scopeKey(metadataIds) {
  const ids = (Array.isArray(metadataIds) ? metadataIds : [metadataIds])
    .map((id) => String(id || '').trim())
    .filter(Boolean)
    .sort()
  return ids.join('\u0001')
}

export function catalogueIdentityFromStandard(standard) {
  if (!standard) return null
  return {
    standardId: Number(standard.id),
    configKey: String(standard.config_key || ''),
    contentHash: String(standard.content_hash || ''),
    rowCount: Number(standard.row_count || 0),
    blocked: Boolean(standard.activation_blocked),
  }
}

export function catalogueIdentityMatches(stored, standard) {
  if (!stored || !standard) return false
  if (standard.activation_blocked) return false
  if (Number(stored.standardId) !== Number(standard.id)) return false
  if (String(stored.configKey || '') !== String(standard.config_key || '')) return false
  if (String(stored.contentHash || '') !== String(standard.content_hash || '')) return false
  if (Number(stored.rowCount || 0) !== Number(standard.row_count || 0)) return false
  return true
}

function emptyColumn() {
  return {
    matches: null,
    retrievalMode: '',
    error: '',
    loading: false,
    stage: '',
    progress: null,
    waitingMessage: '',
    generation: 0,
    standardId: null,
    configKey: '',
    contentHash: '',
    rowCount: 0,
    suggestionSourceId: null,
    jobId: '',
    attachToken: '',
    picks: {},
  }
}

function emptySession(metadataIds) {
  return {
    metadataIds: scopeKey(metadataIds).split('\u0001').filter(Boolean),
    modalOpen: false,
    targetColumn: '',
    columns: {},
  }
}

function notify() {
  listeners.forEach((fn) => {
    try { fn() } catch { /* ignore listener errors */ }
  })
}

function persist() {
  if (!canUseSession()) return
  try {
    sessionStorage.setItem(SUGGEST_SESSION_KEY, JSON.stringify({
      liveScope,
      sessions,
    }))
  } catch {
    // Quota or private mode: keep the in-memory store.
  }
}

function hydrate() {
  if (hydrated) return
  hydrated = true
  if (!canUseSession()) return
  try {
    const raw = sessionStorage.getItem(SUGGEST_SESSION_KEY)
    if (!raw) return
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed === 'object' && parsed.sessions && typeof parsed.sessions === 'object') {
      sessions = parsed.sessions
      liveScope = String(parsed.liveScope || '')
    }
  } catch {
    sessions = {}
  }
}

function ensureHydrated() {
  if (!hydrated) hydrate()
}

function sessionFor(metadataIds, create = false) {
  ensureHydrated()
  const key = scopeKey(metadataIds)
  if (!key) return null
  if (!sessions[key] && create) sessions[key] = emptySession(metadataIds)
  return sessions[key] || null
}

function columnFor(session, column, create = false) {
  if (!session || !column) return null
  if (!session.columns[column] && create) session.columns[column] = emptyColumn()
  return session.columns[column] || null
}

export function getSuggestEpoch() {
  return epoch
}

export function setLiveSuggestScope(metadataIds) {
  ensureHydrated()
  liveScope = scopeKey(metadataIds)
  persist()
  notify()
}

export function getLiveSuggestScope() {
  ensureHydrated()
  return liveScope
}

export function getSuggestSnapshot(metadataIds) {
  ensureHydrated()
  const key = metadataIds == null ? liveScope : scopeKey(metadataIds)
  const session = key ? sessions[key] : null
  return session ? JSON.parse(JSON.stringify(session)) : emptySession(metadataIds || [])
}

export function subscribeSuggestSession(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function beginSuggest({
  metadataIds,
  column,
  standard,
  suggestionSourceId = null,
} = {}) {
  const session = sessionFor(metadataIds, true)
  const col = columnFor(session, column, true)
  col.generation = Number(col.generation || 0) + 1
  const identity = catalogueIdentityFromStandard(standard) || {}
  col.standardId = identity.standardId ?? null
  col.configKey = identity.configKey || ''
  col.contentHash = identity.contentHash || ''
  col.rowCount = identity.rowCount || 0
  col.suggestionSourceId = suggestionSourceId == null ? col.standardId : Number(suggestionSourceId)
  col.loading = true
  col.error = ''
  col.stage = 'queued'
  col.progress = null
  col.waitingMessage = ''
  col.jobId = ''
  col.attachToken = ''
  col.matches = null
  col.picks = {}
  col.retrievalMode = ''
  session.modalOpen = true
  session.targetColumn = column
  persist()
  notify()
  return {
    epoch,
    metadataIds: session.metadataIds,
    column,
    generation: col.generation,
    standardId: col.standardId,
    configKey: col.configKey,
    contentHash: col.contentHash,
    rowCount: col.rowCount,
  }
}

export function updateSuggestProgress(capture, patch = {}) {
  if (!capture || capture.epoch !== epoch) return false
  const session = sessionFor(capture.metadataIds, false)
  const col = columnFor(session, capture.column, false)
  if (!col || Number(col.generation) !== Number(capture.generation)) return false
  Object.assign(col, patch)
  persist()
  notify()
  return true
}

export function completeSuggest(capture, result = {}) {
  if (!capture || capture.epoch !== epoch) return false
  const session = sessionFor(capture.metadataIds, true)
  const col = columnFor(session, capture.column, true)
  if (Number(col.generation) !== Number(capture.generation)) return false
  if (result.error) {
    col.error = String(result.error)
    col.loading = false
    col.stage = ''
    persist()
    notify()
    return true
  }
  if (result.matches) col.matches = result.matches
  if (result.retrievalMode != null) col.retrievalMode = result.retrievalMode
  col.loading = false
  col.stage = ''
  col.waitingMessage = ''
  col.jobId = ''
  col.attachToken = ''
  col.error = ''
  persist()
  notify()
  return true
}

export function setSuggestMatches(metadataIds, column, matches, retrievalMode = '', generation = null) {
  const session = sessionFor(metadataIds, true)
  const col = columnFor(session, column, true)
  if (generation != null && Number(col.generation) !== Number(generation)) return false
  col.matches = matches || null
  if (retrievalMode) col.retrievalMode = retrievalMode
  persist()
  notify()
  return true
}

export function setSuggestModal(metadataIds, { open, targetColumn } = {}) {
  const session = sessionFor(metadataIds, true)
  if (open != null) session.modalOpen = Boolean(open)
  if (targetColumn != null) session.targetColumn = String(targetColumn || '')
  persist()
  notify()
}

export function setSuggestPicks(metadataIds, column, picks) {
  const session = sessionFor(metadataIds, true)
  const col = columnFor(session, column, true)
  col.picks = picks && typeof picks === 'object' ? { ...picks } : {}
  persist()
  notify()
}

export function clearSuggestPicks(metadataIds, column) {
  setSuggestPicks(metadataIds, column, {})
}

/**
 * The user changed a column's catalogue: forget its Suggest run.
 * Bumps the generation so an in-flight POST or poll for the old catalogue is
 * ignored when it lands, stops the poller and cancels the queued server job.
 */
export function discardSuggestColumn(metadataIds, column, { fetchImpl = fetch, authInit = {} } = {}) {
  const session = sessionFor(metadataIds, false)
  const col = columnFor(session, column, false)
  if (!col) return false
  const jobId = col.jobId || ''
  const token = col.attachToken || ''
  if (jobId) stopPoller(jobId)
  col.generation = Number(col.generation || 0) + 1
  col.matches = null
  col.picks = {}
  col.error = ''
  col.loading = false
  col.stage = ''
  col.progress = null
  col.waitingMessage = ''
  col.jobId = ''
  col.attachToken = ''
  if (session.targetColumn === column) session.modalOpen = false
  persist()
  notify()
  if (jobId && token) {
    fetchImpl(
      `/api/catalogue/match-nco/${encodeURIComponent(jobId)}?attach_token=${encodeURIComponent(token)}`,
      { ...authInit, method: 'DELETE' },
    ).catch(() => {})
  }
  try {
    if (jobId && canUseSession()) sessionStorage.removeItem(`${NCO_JOB_PREFIX}${column || ''}`)
  } catch { /* ignore */ }
  return true
}

export function setDesktopJob(capture, jobId, attachToken) {
  return updateSuggestProgress(capture, {
    jobId: String(jobId || ''),
    attachToken: String(attachToken || ''),
    loading: true,
  })
}

/**
 * Clear matches/picks whose catalogue no longer matches.
 * ``standards == null`` means the standards list has not loaded yet: only the
 * per-column catalogue switch is checked, never the identity (which would
 * otherwise wipe every restored result on mount).
 */
export function dropStaleCatalogueMatches(metadataIds, standards, columnStandardId = {}) {
  const session = sessionFor(metadataIds, false)
  if (!session) return false
  const standardsKnown = Array.isArray(standards)
  const byId = new Map((standards || []).map((s) => [Number(s.id), s]))
  let changed = false
  Object.entries(session.columns || {}).forEach(([column, col]) => {
    const chosen = columnStandardId?.[column]
    if (chosen != null && col.standardId != null && Number(chosen) !== Number(col.standardId)) {
      col.matches = null
      col.picks = {}
      changed = true
      if (session.targetColumn === column) session.modalOpen = false
      return
    }
    const standard = byId.get(Number(col.standardId))
    const stored = {
      standardId: col.standardId,
      configKey: col.configKey,
      contentHash: col.contentHash,
      rowCount: col.rowCount,
    }
    if (!col.matches && !Object.keys(col.picks || {}).length) return
    if (standardsKnown && !catalogueIdentityMatches(stored, standard)) {
      col.matches = null
      col.picks = {}
      col.error = ''
      changed = true
      if (session.targetColumn === column) session.modalOpen = false
    }
  })
  if (changed) {
    persist()
    notify()
  }
  return changed
}

/**
 * Overlay order helper:
 * server classifications, draft/session overlay, stale cleanup, identity drop.
 * Saved column codes win over stale session picks.
 */
export function overlaySuggestSession(serverState, metadataIds, standards = null) {
  const session = getSuggestSnapshot(metadataIds)
  const nextMatches = { ...(serverState.ncoMatchesByCol || {}) }
  const nextPicks = {}
  Object.entries(session.columns || {}).forEach(([column, col]) => {
    if (col.matches) nextMatches[column] = col.matches
    nextPicks[column] = { ...(col.picks || {}) }
  })
  dropStaleCatalogueMatches(metadataIds, standards, serverState.columnStandardId || {})
  const cleaned = getSuggestSnapshot(metadataIds)
  const matches = { ...(serverState.ncoMatchesByCol || {}) }
  Object.entries(cleaned.columns || {}).forEach(([column, col]) => {
    if (col.matches) matches[column] = col.matches
  })
  const codes = serverState.columnCodes || {}
  Object.keys(nextPicks).forEach((column) => {
    const rows = codes[column] || []
    const picks = { ...(cleaned.columns?.[column]?.picks || nextPicks[column] || {}) }
    Object.keys(picks).forEach((value) => {
      const row = rows.find((item) => String(item?.value || '') === String(value))
      const saved = String(row?.code || '').trim()
      const pickCode = String(picks[value]?.code || '').trim()
      if (saved && saved !== '-' && pickCode && saved !== pickCode) delete picks[value]
    })
    nextPicks[column] = picks
  })
  return {
    ncoMatchesByCol: matches,
    modalOpen: Boolean(cleaned.modalOpen),
    targetColumn: cleaned.targetColumn || '',
    picksByCol: nextPicks,
  }
}

export function resetSuggestSessionMemory() {
  sessions = {}
  liveScope = ''
  hydrated = true
}

export function clearSuggestWorkspace() {
  epoch += 1
  stopAllSuggestJobs()
  sessions = {}
  liveScope = ''
  hydrated = true
  if (canUseSession()) {
    try { sessionStorage.removeItem(SUGGEST_SESSION_KEY) } catch { /* ignore */ }
    try {
      const keys = []
      for (let i = 0; i < sessionStorage.length; i += 1) {
        const key = sessionStorage.key(i)
        if (key && key.startsWith(NCO_JOB_PREFIX)) keys.push(key)
      }
      keys.forEach((key) => sessionStorage.removeItem(key))
    } catch { /* ignore */ }
  }
  notify()
  return epoch
}

export function restoreSuggestSessionFromStorage() {
  hydrated = false
  hydrate()
  notify()
}

const dockerInflight = new Map()
const pollers = new Map()
let pollIntervalMs = 1500

export function setSuggestPollInterval(ms) {
  pollIntervalMs = Number(ms) || 1500
}

function inflightKey(capture) {
  return `${scopeKey(capture.metadataIds)}|${capture.column}|${capture.generation}|${capture.epoch}`
}

export function getDockerInflight(capture) {
  if (!capture) return null
  return dockerInflight.get(inflightKey(capture)) || null
}

export function listDockerInflight() {
  return Array.from(dockerInflight.keys())
}

export function getPoller(jobId) {
  return pollers.get(String(jobId || '')) || null
}

function stopPoller(jobId) {
  const key = String(jobId || '')
  const poller = pollers.get(key)
  if (!poller) return
  if (poller.timer) clearTimeout(poller.timer)
  pollers.delete(key)
}

export function stopAllSuggestJobs() {
  dockerInflight.clear()
  Array.from(pollers.keys()).forEach((jobId) => stopPoller(jobId))
}

// GET/DELETE init for job polling: only the Authorization header from the POST.
function pollAuthInit(request, authInit) {
  if (authInit) return authInit
  const auth = request?.init?.headers?.Authorization
  return auth ? { headers: { Authorization: auth } } : {}
}

export function startDockerSuggest(capture, request, { fetchImpl = fetch, onSettled, authInit } = {}) {
  const key = inflightKey(capture)
  const existing = dockerInflight.get(key)
  if (existing) return existing
  const promise = Promise.resolve()
    .then(() => fetchImpl(request.url, request.init))
    .then(async (res) => {
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        const message = request.errorMessage
          ? request.errorMessage(err)
          : (err.detail || 'Suggest failed')
        completeSuggest(capture, { error: message })
        return { ok: false, error: message }
      }
      const data = await res.json()
      if (data?.job_id) {
        setDesktopJob(capture, data.job_id, data.attach_token)
        try {
          if (canUseSession()) {
            sessionStorage.setItem(
              `${NCO_JOB_PREFIX}${capture.column || ''}`,
              JSON.stringify({ job_id: String(data.job_id), attach_token: String(data.attach_token || '') }),
            )
          }
        } catch { /* ignore */ }
        if (String(data.status || '') === 'done' && data.matches) {
          completeSuggest(capture, {
            matches: data.matches,
            retrievalMode: data.retrieval_mode,
          })
          return { ok: true, data, done: true }
        }
        ensurePoll(String(data.job_id), capture, {
          fetchImpl,
          authInit: pollAuthInit(request, authInit),
          attachToken: data.attach_token,
          standardName: request.standardName,
          maxWaitSec: data.max_wait_sec,
          errorMessage: request.errorMessage,
        })
        return { ok: true, data, done: false }
      }
      completeSuggest(capture, {
        matches: data.matches || {},
        retrievalMode: data.retrieval_mode,
      })
      return { ok: true, data, done: true }
    })
    .catch((err) => {
      completeSuggest(capture, { error: err?.message || 'Suggest failed' })
      return { ok: false, error: err?.message || 'Suggest failed' }
    })
    .finally(() => {
      dockerInflight.delete(key)
      if (typeof onSettled === 'function') onSettled()
    })
  dockerInflight.set(key, promise)
  return promise
}

export function ensurePoll(jobId, capture, options = {}) {
  const key = String(jobId || '')
  if (!key) return null
  const existing = pollers.get(key)
  if (existing) return existing
  const fetchImpl = options.fetchImpl || fetch
  const poller = {
    jobId: key,
    capture,
    timer: null,
    startedAt: Date.now(),
    claimed: false,
    maxWaitSec: Number(options.maxWaitSec) || 600,
  }
  pollers.set(key, poller)

  const tick = () => {
    if (!pollers.has(key)) return
    if (capture.epoch !== epoch) {
      stopPoller(key)
      return
    }
    fetchImpl(`/api/catalogue/match-nco/${encodeURIComponent(key)}`, options.authInit || {})
      .then(async (res) => {
        if (res.status === 404) {
          try {
            if (canUseSession()) sessionStorage.removeItem(`${NCO_JOB_PREFIX}${capture.column || ''}`)
          } catch { /* ignore */ }
          updateSuggestProgress(capture, {
            jobId: '',
            attachToken: '',
            loading: false,
            stage: '',
            error: '',
          })
          stopPoller(key)
          return null
        }
        if (!res.ok) {
          const err = await res.json().catch(() => ({}))
          const message = options.errorMessage
            ? options.errorMessage(err)
            : (err.detail || 'Suggest failed')
          throw new Error(message)
        }
        return res.json()
      })
      .then((data) => {
        if (!data || !pollers.has(key)) return
        updateSuggestProgress(capture, {
          stage: data.stage || data.status || '',
          progress: data.progress || null,
          waitingMessage: data.worker_message || '',
          loading: true,
        })
        const status = String(data.status || '')
        const maxWait = Number(data.max_wait_sec) || poller.maxWaitSec
        poller.maxWaitSec = maxWait
        if (data.claimed_at && !poller.claimed) {
          poller.claimed = true
          poller.startedAt = Date.now()
        }
        const finished = status === 'done' || status === 'error' || status === 'cancelled'
        if (poller.claimed) {
          const elapsed = (Date.now() - poller.startedAt) / 1000
          if (elapsed > maxWait && !finished) {
            completeSuggest(capture, {
              error: `Timed out waiting for ${options.standardName || 'classification'} match. You can Suggest again — a finished job may still be cached briefly.`,
            })
            stopPoller(key)
            return
          }
        } else if (!finished) {
          // No worker has claimed the job. Polling keeps the server from expiring
          // a queued job, so without this the client would poll forever.
          const unclaimedWait = Number(options.unclaimedWaitSec) || maxWait
          const queued = (Date.now() - poller.startedAt) / 1000
          if (queued > unclaimedWait) {
            const reason = data.worker_message ? ` (${data.worker_message})` : ''
            completeSuggest(capture, {
              error: `No processing service picked up the ${options.standardName || 'classification'} match within ${Math.round(unclaimedWait / 60) || 1} min${reason}. Start the app's processing service and Suggest again.`,
            })
            stopPoller(key)
            try {
              if (canUseSession()) sessionStorage.removeItem(`${NCO_JOB_PREFIX}${capture.column || ''}`)
            } catch { /* ignore */ }
            const token = options.attachToken || ''
            if (token) {
              fetchImpl(
                `/api/catalogue/match-nco/${encodeURIComponent(key)}?attach_token=${encodeURIComponent(token)}`,
                { ...(options.authInit || {}), method: 'DELETE' },
              ).catch(() => {})
            }
            return
          }
        }
        if (status === 'done') {
          completeSuggest(capture, {
            matches: data.matches || {},
            retrievalMode: data.retrieval_mode,
          })
          try {
            if (canUseSession()) sessionStorage.removeItem(`${NCO_JOB_PREFIX}${capture.column || ''}`)
          } catch { /* ignore */ }
          stopPoller(key)
          return
        }
        if (status === 'error' || status === 'cancelled') {
          const message = options.errorMessage
            ? options.errorMessage({ detail: data.error })
            : (data.error || 'Suggest failed')
          completeSuggest(capture, { error: message })
          try {
            if (canUseSession()) sessionStorage.removeItem(`${NCO_JOB_PREFIX}${capture.column || ''}`)
          } catch { /* ignore */ }
          stopPoller(key)
          return
        }
        poller.timer = setTimeout(tick, pollIntervalMs)
      })
      .catch((err) => {
        completeSuggest(capture, { error: err?.message || 'Suggest failed' })
        stopPoller(key)
      })
  }
  tick()
  return poller
}

export function stopWaitingSuggest(capture, { fetchImpl = fetch, authInit = {} } = {}) {
  const session = sessionFor(capture?.metadataIds, false)
  const col = columnFor(session, capture?.column, false)
  const jobId = col?.jobId || ''
  const token = col?.attachToken || ''
  if (jobId) stopPoller(jobId)
  updateSuggestProgress(capture, {
    loading: false,
    stage: '',
    waitingMessage: '',
    jobId: '',
    attachToken: '',
  })
  if (jobId && token) {
    fetchImpl(
      `/api/catalogue/match-nco/${encodeURIComponent(jobId)}?attach_token=${encodeURIComponent(token)}`,
      { ...authInit, method: 'DELETE' },
    ).catch(() => {})
  }
  try {
    if (canUseSession()) sessionStorage.removeItem(`${NCO_JOB_PREFIX}${capture?.column || ''}`)
  } catch { /* ignore */ }
}

export function resumeDesktopJobs(metadataIds, options = {}) {
  const session = sessionFor(metadataIds, false)
  if (!session) return
  Object.entries(session.columns || {}).forEach(([column, col]) => {
    if (!col?.jobId) return
    const capture = {
      epoch,
      metadataIds: session.metadataIds,
      column,
      generation: col.generation,
      standardId: col.standardId,
    }
    ensurePoll(col.jobId, capture, { attachToken: col.attachToken, ...options })
  })
}
