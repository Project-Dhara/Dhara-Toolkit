/**
 * Preview Continue wait-screen navigation and persist redirect rules.
 * Run: node --test src/lib/continueWaitNav.test.mjs  (from frontend/)
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  continuePersistOutcome,
  createContinueWaitFlag,
  groupingHrefAfterPersist,
  markContinueWaitLeft,
  markContinueWaitMounted,
  markContinueWaitStarted,
  markContinueWaitUnmounted,
  shouldOpenGroupingAfterPersist,
} from './continueWaitNav.js'

const here = dirname(fileURLToPath(import.meta.url))
const reviewSrc = readFileSync(resolve(here, '../components/pdf/PdfReview.jsx'), 'utf8')
const persistApprovedSrc = readFileSync(
  resolve(here, '../../../backend/app/api/routes/pdf.py'),
  'utf8',
)
const persistGroupSrc = readFileSync(
  resolve(here, '../../../backend/app/services/jobs/pdf_review.py'),
  'utf8',
)
const persistGateSrc = readFileSync(
  resolve(here, '../../../backend/app/services/jobs/persist_approved_gate.py'),
  'utf8',
)

function startWait(flag) {
  markContinueWaitMounted(flag, false)
  markContinueWaitStarted(flag)
}

function completePersist(flag, { jobId = 'job-1', tableCount = 3, ok = true } = {}) {
  return continuePersistOutcome({ flag, ok, jobId, tableCount })
}

const waitBranch = reviewSrc.slice(
  reviewSrc.indexOf('if (continuing) {'),
  reviewSrc.indexOf('// Zero tables:'),
)
const persistFetch = reviewSrc.slice(
  reviewSrc.indexOf('/persist-approved'),
  reviewSrc.indexOf('/persist-approved') + 900,
)

// Wait screen uses the same stage navigation and Files dialog as Preview.
assert.match(waitBranch, /onGoToStep=\{handleContinueWaitGoToStep\}/)
assert.match(waitBranch, /<FilesReturnChoiceDialog/)
assert.match(reviewSrc, /handleContinueWaitGoToStep/)
assert.match(reviewSrc, /continueWaitActiveRef/)

// persist-approved stays independent of wait-screen lifetime.
assert.doesNotMatch(persistFetch, /AbortController/)
assert.doesNotMatch(persistFetch, /signal:/)
assert.doesNotMatch(reviewSrc, /persist-approved[\s\S]{0,400}abort\(/)
assert.match(persistApprovedSrc, /await run_persist_approved\(/)
assert.match(persistGateSrc, /asyncio\.to_thread\(_invoke, call_kwargs\)/)
assert.match(persistGateSrc, /asyncio\.shield\(/)
assert.match(persistGateSrc, /pdf_review\.persist_approved_and_group\(\*\*call_kwargs\)/)
assert.match(persistGroupSrc, /def persist_approved_and_group/)

// Stay on wait screen → Grouping.
{
  const flag = createContinueWaitFlag()
  startWait(flag)
  const outcome = completePersist(flag, { tableCount: 4 })
  assert.equal(outcome.navigate, true)
  assert.equal(outcome.href, '/console/grouping?jobId=job-1')
  assert.equal(outcome.showPreviewError, false)
}

// Single-table extract keeps skipGrouping=1.
{
  const flag = createContinueWaitFlag()
  startWait(flag)
  const outcome = completePersist(flag, { tableCount: 1 })
  assert.equal(outcome.navigate, true)
  assert.equal(outcome.href, '/console/grouping?jobId=job-1&skipGrouping=1')
  assert.equal(groupingHrefAfterPersist('job-1', 1), '/console/grouping?jobId=job-1&skipGrouping=1')
}

function leaveToAppPage(page) {
  const flag = createContinueWaitFlag()
  startWait(flag)
  // Sidebar / route change unmounts PdfReview.
  markContinueWaitUnmounted(flag)
  const outcome = completePersist(flag)
  assert.equal(outcome.navigate, false, `${page}: no forced redirect`)
  assert.equal(outcome.href, null)
  assert.equal(shouldOpenGroupingAfterPersist(flag), false)
}

leaveToAppPage('Dashboard')
leaveToAppPage('Catalogue')
leaveToAppPage('Settings')
leaveToAppPage('Files')

// Preview stage stays on /console/review and may not unmount PdfReview.
{
  const flag = createContinueWaitFlag()
  startWait(flag)
  markContinueWaitLeft(flag)
  const outcome = completePersist(flag)
  assert.equal(outcome.navigate, false, 'Preview: remain on Preview')
  assert.equal(outcome.href, null)
}

// Grouping finishes after navigation: live flag is false, no redirect.
{
  const flag = createContinueWaitFlag()
  startWait(flag)
  const capturedAtStart = flag.current
  markContinueWaitUnmounted(flag)
  assert.equal(capturedAtStart, true, 'a start-of-Continue snapshot would be stale')
  assert.equal(shouldOpenGroupingAfterPersist(flag), false, 'completion reads the current ref')
  assert.equal(completePersist(flag).navigate, false)
}

// Continue fails: existing Preview error handling, no navigation.
{
  const flag = createContinueWaitFlag()
  startWait(flag)
  const outcome = completePersist(flag, { ok: false })
  assert.equal(outcome.navigate, false)
  assert.equal(outcome.href, null)
  assert.equal(outcome.showPreviewError, true)
}

// Strict Mode: mount, cleanup, remount while Continue is still showing.
{
  const flag = createContinueWaitFlag()
  markContinueWaitMounted(flag, false)
  markContinueWaitStarted(flag)
  markContinueWaitUnmounted(flag)
  markContinueWaitMounted(flag, true)
  assert.equal(shouldOpenGroupingAfterPersist(flag), true)
  assert.equal(completePersist(flag, { tableCount: 2 }).navigate, true)
}

// Completion from an unmounted instance must not redirect.
{
  const flag = createContinueWaitFlag()
  startWait(flag)
  markContinueWaitUnmounted(flag)
  markContinueWaitMounted(flag, false)
  assert.equal(completePersist(flag).navigate, false)
}

// Navigating away does not abort persist-approved.
{
  const flag = createContinueWaitFlag()
  startWait(flag)
  let aborted = false
  let settled = false
  const persist = new Promise((resolve) => {
    setTimeout(() => {
      settled = true
      resolve({ groups: ['same-as-today'] })
    }, 20)
  })
  markContinueWaitUnmounted(flag)
  const body = await persist
  assert.equal(aborted, false)
  assert.equal(settled, true)
  assert.deepEqual(body.groups, ['same-as-today'])
  assert.equal(completePersist(flag).navigate, false)
}

console.log('continueWaitNav.test.mjs: ok')
