/**
 * Suggest reload presentation and Classify match sync.
 *
 * A new Suggest clears only the column that started it. While that column is
 * loading, the modal shows the waiting view and drops the previous result.
 */

export function suggestWaitingVisible(loading) {
  return Boolean(loading)
}

export function suggestWaitingCopy(stage, progress) {
  const current = String(stage || '').trim()
  if (current === 'queued') return 'Waiting to start…'
  if (current === 'loading_model') return 'Getting ready…'
  if (current === 'preparing_index') return 'Preparing suggestions…'
  if (current === 'matching') {
    const done = progress?.done
    const total = progress?.total
    if (total != null && done != null) return `Finding codes… ${done} of ${total}`
    return 'Finding codes…'
  }
  return 'Finding codes…'
}

export function suggestCaptureIsCurrent(capture, columnState) {
  if (!capture || !columnState) return false
  return Number(columnState.generation) === Number(capture.generation)
}

export function syncColumnMatches(prev, column, state) {
  const current = prev && typeof prev === 'object' ? prev : {}
  if (!column || !state) return current
  if (state.loading && state.matches == null) {
    if (!Object.prototype.hasOwnProperty.call(current, column)) return current
    const next = { ...current }
    delete next[column]
    return next
  }
  if (!state.matches) return current
  const existing = current[column]
  if (existing === state.matches) return current
  if (existing && JSON.stringify(existing) === JSON.stringify(state.matches)) return current
  return { ...current, [column]: state.matches }
}
