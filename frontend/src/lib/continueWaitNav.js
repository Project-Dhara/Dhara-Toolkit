// Preview Continue wait-screen navigation. No React here so node tests can
// import the lifecycle flag and redirect rules directly.

export function createContinueWaitFlag() {
  return { current: false }
}

/** Restore the wait flag after mount / Strict Mode remount. */
export function markContinueWaitMounted(flag, waitScreenActive) {
  if (!flag) return
  flag.current = Boolean(waitScreenActive)
}

export function markContinueWaitUnmounted(flag) {
  if (!flag) return
  flag.current = false
}

export function markContinueWaitStarted(flag) {
  if (!flag) return
  flag.current = true
}

export function markContinueWaitLeft(flag) {
  if (!flag) return
  flag.current = false
}

/** Read the live flag at persist completion — never a value captured at Continue start. */
export function shouldOpenGroupingAfterPersist(flag) {
  return Boolean(flag && flag.current)
}

export function groupingHrefAfterPersist(jobId, tableCount) {
  const params = new URLSearchParams({ jobId: String(jobId || '') })
  if (Number(tableCount) <= 1) params.set('skipGrouping', '1')
  return `/console/grouping?${params.toString()}`
}

/**
 * Decide the post-persist UI action from the current wait flag.
 * Continue failure stays on Preview and never navigates.
 */
export function continuePersistOutcome({ flag, ok, jobId, tableCount }) {
  if (!ok) {
    return { navigate: false, href: null, showPreviewError: true }
  }
  if (!shouldOpenGroupingAfterPersist(flag)) {
    return { navigate: false, href: null, showPreviewError: false }
  }
  return {
    navigate: true,
    href: groupingHrefAfterPersist(jobId, tableCount),
    showPreviewError: false,
  }
}
