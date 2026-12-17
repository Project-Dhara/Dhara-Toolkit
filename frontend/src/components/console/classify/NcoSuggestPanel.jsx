'use client'

import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import NcoHierarchy, { classificationLevelLabel } from './NcoHierarchy'
import OfficialSourceLink from './OfficialSourceLink'
import { isStandardCode, officialClassificationSource } from '../../../lib/classifyColumns'

/** Merge primary + candidates + alternatives, deduped by code. */
function candidateList(match) {
  if (!match || match.status === 'not_an_occupation') return []
  const out = []
  const seen = new Set()
  const push = (item) => {
    if (!item) return
    const code = String(item.code || '').trim()
    if (!code) return
    if (seen.has(code)) return
    seen.add(code)
    out.push(item)
  }
  if (match.code && String(match.code).trim()) {
    push({
      code: match.code,
      level: match.level,
      title: match.title,
      standard_id: match.standard_id,
      ancestors: match.ancestors,
      division_code: match.division_code,
      division_title: match.division_title,
      subdivision_code: match.subdivision_code,
      subdivision_title: match.subdivision_title,
      group_code: match.group_code,
      group_title: match.group_title,
      family_code: match.family_code,
      family_title: match.family_title,
    })
  }
  if (Array.isArray(match.candidates)) {
    for (const c of match.candidates) push(c)
  }
  if (Array.isArray(match.alternatives)) {
    for (const c of match.alternatives) push(c)
  }
  if (!out.length && Array.isArray(match.codes) && match.codes.length) {
    for (const code of match.codes) {
      push({ code, level: match.level, title: match.title })
    }
  }
  return out
}

function isResolvedMatch(match, row) {
  if (!match) return false
  if (match.chosen || match.status === 'steward_pick') return true
  const rowCode = String(row?.code || '').trim()
  const matchCode = String(match.code || '').trim()
  return Boolean(rowCode && matchCode && rowCode === matchCode)
}

/** Chip face is title-only; code stays in tooltip / selected detail. */
function pillLabel(candidate) {
  return String(candidate?.title || '').trim() || '—'
}

/**
 * Seed Confirm picks when the panel opens.
 *
 * Only restore picks already written on the row (prior Confirm / high auto-fill).
 * Unchosen suggestions — single or multi — stay out of pending until the steward
 * explicitly selects them, so Confirm never fills rows they skipped.
 */
function seedPendingFromCodes(codes, ncoMatches) {
  const next = {}
  if (!ncoMatches || !Array.isArray(codes)) return next
  for (const row of codes) {
    const value = row?.value
    if (value == null || value === '') continue
    const m = ncoMatches[value]
    if (!m || m.status === 'not_an_occupation') continue
    if (m.status === 'unmatched' && !String(m.code || '').trim()) continue
    const candidates = candidateList(m)
    if (!candidates.length) continue

    // Grid code only — never seed from the suggestion primary (m.code).
    const code = String(row.code || '').trim()
    if (!code || code === '-') continue
    const match = candidates.find((c) => String(c.code || '').trim() === code)
    if (match) next[value] = match
  }
  return next
}

function asCandidate(match) {
  const list = candidateList(match)
  return list[0] || null
}

/** Grid already has a real code applied (Confirm / auto-fill). */
function isRowFilled(row) {
  const code = String(row?.code || '').trim()
  return Boolean(code && code !== '-' && isStandardCode(code))
}

/** Unconfirmed (still need a pick) first; stable order within each group. */
function sortUnconfirmedFirst(rows) {
  if (!Array.isArray(rows)) return []
  return rows
    .map((row, index) => ({ row, index }))
    .sort((a, b) => {
      const aDone = isRowFilled(a.row)
      const bDone = isRowFilled(b.row)
      if (aDone !== bDone) return aDone ? 1 : -1
      return a.index - b.index
    })
    .map(({ row }) => row)
}

/** Modal preview of classification suggestions for the active column. */
export default function NcoSuggestPanel({
  open,
  onClose,
  codes,
  ncoError,
  ncoRetrievalMode = '',
  ncoLoading,
  ncoMatches,
  ncoStage = '',
  ncoProgress = null,
  ncoWaitingMessage = '',
  needsStandard = false,
  onGoSettings,
  onFillAiFallback,
  fillAiLoading = false,
  onConfirmPicks,
  onClearPick,
  restoredPicks,
  onPicksChange,
  onStopWaiting,
  showStopWaiting = false,
  classificationStandardName = '',
  classificationStandardKey = '',
}) {
  // Prefer the catalogue name from the Classify dropdown; avoid bare "classification".
  const standardName = String(classificationStandardName || '').trim() || 'Classification'
  const officialSource = officialClassificationSource({
    configKey: classificationStandardKey,
    name: standardName,
  })
  const [pendingByValue, setPendingByValue] = useState({})

  const matchesKey = useMemo(() => {
    if (!ncoMatches) return ''
    return Object.keys(ncoMatches).sort().join('\0')
  }, [ncoMatches])

  useEffect(() => {
    if (!open) return
    // Seed once per open / new match set. Do not re-seed on every codes edit —
    // clearing a filled row must not wipe other in-progress pending picks.
    const seeded = seedPendingFromCodes(codes, ncoMatches)
    const restored = restoredPicks && typeof restoredPicks === 'object' ? restoredPicks : {}
    const next = { ...seeded }
    Object.entries(restored).forEach(([value, pick]) => {
      const row = (codes || []).find((item) => item?.value === value)
      const saved = String(row?.code || '').trim()
      const pickCode = String(pick?.code || '').trim()
      if (!pickCode) return
      if (!saved || saved === '-' || saved === pickCode) next[value] = pick
    })
    setPendingByValue(next)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional: codes/ncoMatches via matchesKey/open
  }, [open, matchesKey])

  useEffect(() => {
    if (!open) return
    onPicksChange?.(pendingByValue)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- persist in-progress picks
  }, [open, pendingByValue])

  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const pendingCount = Object.keys(pendingByValue).length

  const displayRows = useMemo(() => sortUnconfirmedFirst(codes), [codes])

  const handleConfirm = () => {
    // Parent closes the modal (and clears ncoPanelOpen) before applying picks.
    onConfirmPicks?.(pendingByValue)
  }

  /** Drop a pending pick; if the grid already has that code, clear the table cell. */
  const unselectValue = (value, candidateCode) => {
    const row = (codes || []).find((r) => r.value === value)
    const rowCode = String(row?.code || '').trim()
    const code = String(candidateCode || '').trim()
    const clearFilled = Boolean(rowCode && rowCode !== '-' && code && rowCode === code)
    setPendingByValue((prev) => {
      if (!prev[value]) return prev
      const next = { ...prev }
      delete next[value]
      return next
    })
    if (clearFilled) onClearPick?.(value)
  }

  const stageCopy = (() => {
    const stage = String(ncoStage || '').trim()
    if (stage === 'loading_model') return 'Loading embedding model…'
    if (stage === 'preparing_index') return `Preparing ${standardName} index…`
    if (stage === 'matching') {
      const done = ncoProgress?.done
      const total = ncoProgress?.total
      if (total != null && done != null) {
        return `Matching values… (${done}/${total})`
      }
      return 'Matching values…'
    }
    if (stage === 'queued') return 'Queued — waiting for the processing service…'
    if (ncoWaitingMessage) return ncoWaitingMessage
    return `Matching values to ${standardName}…`
  })()

  if (!open || typeof document === 'undefined') return null

  return createPortal(
    <div
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-black/35 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="nco-preview-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose?.()
      }}
    >
      <div className="flex max-h-[min(720px,88vh)] w-full max-w-4xl flex-col overflow-hidden rounded-xl bg-surface shadow-dhara">
        <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0">
            <div className="flex min-w-0 items-center gap-2">
              <h2 id="nco-preview-title" className="m-0 text-[16px] font-bold text-ink">
                {standardName} code suggestion
              </h2>
              <OfficialSourceLink source={officialSource} />
            </div>
            <p className="m-0 mt-1 max-w-[40rem] text-[13px] leading-snug text-ink-soft">
              {needsStandard
                ? 'Matching needs a classification standard selected in Settings. Or fill definitions with AI without classification codes.'
                : 'For discrepancies, kindly refer to the official source via the link above.'}
            </p>
          </div>
          <button
            type="button"
            className="flex h-8 w-8 flex-none items-center justify-center rounded-md text-ink-soft transition-colors hover:bg-cream hover:text-ink"
            aria-label="Close preview"
            onClick={onClose}
          >
            <X className="h-4 w-4" strokeWidth={2} aria-hidden />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {ncoError && <div className="mb-3 text-[13px] text-[#b91c1c]">{ncoError}</div>}
          {needsStandard && (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              {onGoSettings && (
                <button
                  type="button"
                  className="h-8 rounded-md border-0 bg-teal px-3 text-[12.5px] font-semibold text-white transition-colors hover:bg-teal-dark"
                  onClick={onGoSettings}
                >
                  Open Settings
                </button>
              )}
              {onFillAiFallback && (
                <button
                  type="button"
                  className="h-8 rounded-md border border-line bg-white px-3 text-[12.5px] font-semibold text-ink-soft transition-colors hover:border-teal/40 hover:text-teal disabled:cursor-default disabled:opacity-50"
                  disabled={fillAiLoading || !codes.length}
                  onClick={onFillAiFallback}
                >
                  {fillAiLoading ? 'Filling…' : 'Fill with AI instead'}
                </button>
              )}
            </div>
          )}
          {ncoLoading && !ncoMatches && (
            <div className="text-[13px] text-ink-soft">
              <div>{stageCopy}</div>
              <div className="mt-1 text-[12px]">
                First run after app start can take several minutes while the embedding model loads.
              </div>
              {showStopWaiting && onStopWaiting && (
                <button
                  type="button"
                  className="mt-3 h-8 rounded-md border border-line bg-white px-3 text-[12.5px] font-semibold text-ink-soft transition-colors hover:border-teal/40 hover:text-teal"
                  onClick={onStopWaiting}
                >
                  Stop waiting
                </button>
              )}
            </div>
          )}
          {ncoMatches && (
            <div className="overflow-x-auto rounded-lg border border-[#cfc6b4]">
              <table className="w-full min-w-[560px] table-fixed border-separate border-spacing-0 text-left">
                <thead>
                  <tr className="bg-[#F4EFE3] text-[11px] uppercase tracking-wide text-[#8E9398]">
                    <th className="w-[34%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">Value</th>
                    <th className="w-[14%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">Level</th>
                    <th className="w-[16%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">Suggested code</th>
                    <th className="w-[36%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">Title</th>
                  </tr>
                </thead>
                <tbody>
                  {displayRows.map((row) => {
                    const m = ncoMatches[row.value]
                    const notOccupation = m?.status === 'not_an_occupation'
                    const resolved = isResolvedMatch(m, row)
                    const candidates = candidateList(m)
                    const multiCandidates = !notOccupation && candidates.length > 1
                    // Unresolved multi: pick UI. Resolved: confirmed title (current UI).
                    // Reopen review: chips stay available under confirmed detail with distinct colors.
                    const needsPick = multiCandidates && !resolved
                    const pending = pendingByValue[row.value]
                    const singleCandidate = !multiCandidates && !notOccupation ? asCandidate(m) : null
                    const needsReviewSingle = Boolean(
                      singleCandidate
                      && !resolved
                      && m
                      && !m.auto_fill
                      && String(singleCandidate.code || '').trim(),
                    )
                    // Grid code (prior Confirm / auto-fill). Chip highlight follows pending only
                    // so click-again can unselect without looking stuck on the old code.
                    const confirmedCode = String(row.code || '').trim()
                    const pendingCode = String(pending?.code || '').trim()
                    const displayCode = pendingCode || (confirmedCode !== '-' ? confirmedCode : '')
                    // Do not preview primary level until the steward picks (chip or Select to apply).
                    // Multi-pick unresolved, or single-candidate "Review before Confirm", both start blank.
                    const awaitingSelection = Boolean(
                      !pending
                      && (
                        (needsPick && !resolved)
                        || needsReviewSingle
                      ),
                    )
                    const displayLevel = pending?.level || (awaitingSelection ? '' : m?.level)
                    const displayTitle = pending?.title || m?.title || (needsPick ? 'Choose a candidate' : '—')
                    const expanded = pending || (resolved ? m : null)
                    // Pending chips often omit standard_id — keep match/standard for labels.
                    const labelContext = (pending?.standard_id || pending?.config_key)
                      ? pending
                      : (m || { standard_id: standardName })
                    const showConfirmedDetail = resolved && !needsPick
                    return (
                      <tr
                        className={needsPick || needsReviewSingle ? 'bg-[#fff6e4]' : (notOccupation ? 'bg-[#f7f3ea]' : 'bg-white')}
                        key={row.value || row.code}
                      >
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top text-[13px] font-semibold leading-snug text-ink break-words">
                          {row.value}
                          {needsPick && (
                            <div className="mt-1 text-[11px] font-semibold uppercase tracking-wide text-[#9a6700]">
                              Multiple {standardName} codes — pick one
                            </div>
                          )}
                          {needsReviewSingle && (
                            <div className="mt-1 text-[11px] font-semibold uppercase tracking-wide text-[#9a6700]">
                              Review before Confirm
                            </div>
                          )}
                          {multiCandidates && resolved && (
                            <div className="mt-1 text-[11px] font-semibold uppercase tracking-wide text-teal">
                              Confirmed — select another to change
                            </div>
                          )}
                          {notOccupation && (
                            <div className="mt-1 text-[11px] font-semibold uppercase tracking-wide text-ink-soft">
                              Not an occupation
                            </div>
                          )}
                        </td>
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top text-[13px] font-medium text-ink">
                          {notOccupation
                            ? '—'
                            : (classificationLevelLabel(displayLevel, labelContext, displayCode) || '—')}
                        </td>
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top text-[13px] font-semibold tabular-nums text-ink">
                          {notOccupation ? '—' : (displayCode || '—')}
                        </td>
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top">
                          {notOccupation ? (
                            <div className="text-[13px] font-semibold leading-snug text-ink-soft break-words">
                              {m.reason || 'Employment status, not an occupation.'}
                            </div>
                          ) : (
                            <>
                              {showConfirmedDetail && (
                                <>
                                  <div className="min-w-0 whitespace-normal break-words text-[13px] font-semibold leading-snug text-ink">
                                    {displayTitle}
                                  </div>
                                  <NcoHierarchy match={expanded || m} />
                                  {m && (
                                    <div className="mt-0.5 text-[11.5px] leading-snug text-ink-soft">
                                      {m.confidence} confidence
                                      {' · confirmed'}
                                    </div>
                                  )}
                                </>
                              )}
                              {!multiCandidates && !showConfirmedDetail && (
                                <>
                                  <div className="min-w-0 whitespace-normal break-words text-[13px] font-semibold leading-snug text-ink">
                                    {displayTitle}
                                  </div>
                                  <NcoHierarchy match={expanded || m} />
                                  {m && (
                                    <div className="mt-0.5 text-[11.5px] leading-snug text-ink-soft">
                                      {m.confidence} confidence
                                      {resolved
                                        ? ' · confirmed'
                                        : (m.auto_fill
                                          ? ' · auto-filled'
                                          : (pending ? ' · selected for Confirm' : ' · review before using'))}
                                    </div>
                                  )}
                                  {needsReviewSingle && singleCandidate && (
                                    <button
                                      type="button"
                                      className={`mt-2 rounded-md border px-2.5 py-1 text-[12.5px] font-semibold transition-colors ${
                                        pending
                                          ? 'border-teal bg-sage/60 text-ink'
                                          : 'border-[#e6d7a8] bg-white text-ink hover:border-teal/50 hover:bg-sage/40'
                                      }`}
                                      onClick={() => {
                                        if (pending) {
                                          unselectValue(row.value, pending.code || singleCandidate?.code)
                                          return
                                        }
                                        setPendingByValue((prev) => ({
                                          ...prev,
                                          [row.value]: singleCandidate,
                                        }))
                                      }}
                                    >
                                      {pending ? 'Selected — click to unselect' : 'Select to apply'}
                                    </button>
                                  )}
                                </>
                              )}
                              {multiCandidates && (
                                <div className={showConfirmedDetail ? 'mt-2' : 'mt-1'}>
                                  <div className="flex flex-wrap gap-1.5">
                                    {candidates.map((c) => {
                                      const code = String(c.code || '').trim()
                                      const picked = Boolean(code && code === pendingCode)
                                      const isConfirmedPick = Boolean(
                                        code
                                        && confirmedCode
                                        && confirmedCode !== '-'
                                        && code === confirmedCode
                                        && resolved
                                        && picked,
                                      )
                                      const label = pillLabel(c)
                                      let chipClass = 'border-[#e6d7a8] bg-white text-ink hover:border-teal/50 hover:bg-sage/40'
                                      if (isConfirmedPick) {
                                        chipClass = 'border-teal bg-teal text-white'
                                      } else if (picked) {
                                        chipClass = 'border-teal bg-sage/60 text-ink'
                                      }
                                      return (
                                        <button
                                          key={`${c.level || ''}-${code}`}
                                          type="button"
                                          title={picked
                                            ? `Click again to unselect · ${code} ${c.title || ''}`.trim()
                                            : `${code} ${c.title || ''}`.trim()}
                                          className={`max-w-full truncate rounded-md border px-2.5 py-1 text-left text-[12.5px] font-semibold transition-colors ${chipClass}`}
                                          onClick={() => {
                                            const curCode = String(pendingByValue[row.value]?.code || '').trim()
                                            if (curCode && curCode === code) {
                                              unselectValue(row.value, code)
                                              return
                                            }
                                            setPendingByValue((prev) => ({
                                              ...prev,
                                              [row.value]: c,
                                            }))
                                          }}
                                        >
                                          {label}
                                          {isConfirmedPick && picked ? ' · confirmed' : ''}
                                        </button>
                                      )
                                    })}
                                  </div>
                                  {pending && (
                                    <div className={`mt-2 rounded-md border px-2.5 py-2 ${
                                      resolved && String(pending.code || '').trim() === confirmedCode
                                        ? 'border-teal bg-teal text-white'
                                        : 'border-teal/40 bg-sage/40 text-ink'
                                    }`}
                                    >
                                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                                        <span className={`text-[13px] font-semibold tabular-nums ${
                                          resolved && String(pending.code || '').trim() === confirmedCode
                                            ? 'text-white'
                                            : 'text-ink'
                                        }`}
                                        >
                                          {String(pending.code || '').trim()}
                                        </span>
                                        <span className={`text-[11.5px] font-medium ${
                                          resolved && String(pending.code || '').trim() === confirmedCode
                                            ? 'text-white/80'
                                            : 'text-ink-soft'
                                        }`}
                                        >
                                          {classificationLevelLabel(
                                            pending.level,
                                            labelContext,
                                            pending.code,
                                          )}
                                          {resolved && String(pending.code || '').trim() === confirmedCode
                                            ? ' · confirmed'
                                            : ' · selected'}
                                        </span>
                                      </div>
                                      <div className={`mt-0.5 min-w-0 whitespace-normal break-words text-[12.5px] font-semibold leading-snug ${
                                        resolved && String(pending.code || '').trim() === confirmedCode
                                          ? 'text-white'
                                          : 'text-ink'
                                      }`}
                                      >
                                        {pending.title || '—'}
                                      </div>
                                      <NcoHierarchy
                                        match={pending}
                                        className={
                                          resolved && String(pending.code || '').trim() === confirmedCode
                                            ? 'text-white/80'
                                            : 'text-ink-soft'
                                        }
                                      />
                                    </div>
                                  )}
                                </div>
                              )}
                            </>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          {!ncoLoading && !ncoMatches && !needsStandard && !ncoError && (
            <div className="text-[13px] text-ink-soft">
              {`Run Suggest ${standardName} codes to generate a preview.`}
            </div>
          )}
        </div>

        {ncoMatches && !needsStandard && (
          <div className="flex flex-none items-center justify-between gap-3 border-t border-line px-5 py-3">
            <span className="text-[12.5px] text-ink-soft">
              {pendingCount
                ? `${pendingCount} selected — Confirm to fill Code and Definition`
                : 'Select suggestions above, then Confirm'}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="h-9 rounded-md border border-line bg-white px-4 text-[13px] font-semibold text-ink-soft transition-colors hover:border-teal/40 hover:text-teal"
                onClick={onClose}
              >
                Close
              </button>
              <button
                type="button"
                className="h-9 rounded-md border-0 bg-teal px-4 text-[13px] font-semibold text-white transition-colors hover:enabled:bg-teal-dark disabled:cursor-default disabled:bg-[#ece4d6] disabled:text-[#a49c8e]"
                disabled={pendingCount === 0}
                onClick={handleConfirm}
              >
                Confirm{pendingCount ? ` (${pendingCount})` : ''}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>,
    document.body,
  )
}
