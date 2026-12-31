'use client'

import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import OfficialSourceLink from './OfficialSourceLink'
import { officialClassificationSource } from '../../../lib/classifyColumns'

function candidateList(match) {
  if (!match) return []
  if (Array.isArray(match.candidates) && match.candidates.length) return match.candidates
  const primary = {
    code: match.lgd_code || match.code,
    title: match.name_english || match.title,
    entity_type: match.entity_type || match.level,
    hierarchy: match.hierarchy,
  }
  const alts = Array.isArray(match.alternates) ? match.alternates : []
  const seen = new Set()
  const out = []
  for (const c of [primary, ...alts]) {
    const code = String(c?.code || c?.lgd_code || '').trim()
    if (!code || seen.has(code)) continue
    seen.add(code)
    out.push(c)
  }
  return out
}

function isRowFilled(row) {
  const code = String(row?.code || '').trim()
  return Boolean(code && code !== '-')
}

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

const SCOPE_MODES = [
  { mode: 'auto', label: 'Auto', hint: 'Find the states from the values that match clearly' },
  { mode: 'all', label: 'All states', hint: 'Match against every state' },
  { mode: 'states', label: 'Choose states', hint: 'Match only within the states you pick' },
]

/** "Match within": Auto (detect the column's states), all states, or chosen states. */
function ScopeControl({ scope, scopeResult, availableStates, onChangeScope, disabled }) {
  const mode = scope?.mode || scopeResult?.mode || 'auto'
  const [picking, setPicking] = useState(mode === 'states')
  const [picked, setPicked] = useState(() => new Set(
    (scope?.states || (mode === 'states' ? scopeResult?.states : null) || []).map(String),
  ))
  useEffect(() => {
    setPicking(mode === 'states')
  }, [mode])
  if (!onChangeScope) return null
  const states = Array.isArray(availableStates) ? availableStates : []
  const active = picking ? 'states' : mode
  const toggle = (code) => setPicked((prev) => {
    const next = new Set(prev)
    if (next.has(code)) next.delete(code)
    else next.add(code)
    return next
  })
  return (
    <div className="border-b border-line px-5 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[12px] font-semibold uppercase tracking-wide text-ink-soft">Match within</span>
        <div className="inline-flex overflow-hidden rounded-md border border-[#cfc6b4]" role="radiogroup" aria-label="Match within">
          {SCOPE_MODES.map((m) => (
            <button
              key={m.mode}
              type="button"
              role="radio"
              aria-checked={active === m.mode}
              title={m.hint}
              disabled={disabled || (m.mode === 'states' && !states.length)}
              className={`px-3 py-1.5 text-[12.5px] font-semibold transition-colors disabled:opacity-50 ${
                active === m.mode ? 'bg-teal text-white' : 'bg-white text-ink hover:bg-sage/40'
              }`}
              onClick={() => {
                if (m.mode === 'states') {
                  setPicking(true)
                  return
                }
                setPicking(false)
                onChangeScope({ mode: m.mode })
              }}
            >
              {m.label}
            </button>
          ))}
        </div>
        {scopeResult?.summary && !picking && (
          <span className="text-[12.5px] text-ink-soft">{scopeResult.summary}</span>
        )}
      </div>
      {picking && (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5">
          {states.map((st) => (
            <label key={st.code} className="inline-flex items-center gap-1.5 text-[12.5px] text-ink">
              <input
                type="checkbox"
                checked={picked.has(String(st.code))}
                disabled={disabled}
                onChange={() => toggle(String(st.code))}
              />
              {st.name}
            </label>
          ))}
          <button
            type="button"
            disabled={disabled || !picked.size}
            className="rounded-md bg-teal px-3 py-1.5 text-[12.5px] font-semibold text-white disabled:opacity-50"
            onClick={() => onChangeScope({ mode: 'states', states: [...picked] })}
          >
            Match in {picked.size || 'no'} state{picked.size === 1 ? '' : 's'}
          </button>
        </div>
      )}
      <p className="m-0 mt-1.5 text-[11.5px] leading-snug text-ink-soft">
        States/UTs themselves always match. Only states with detailed codes are listed.
      </p>
    </div>
  )
}

/** Modal preview of LGD suggestions (same fields as lgd_explorer result cards). */
export default function LgdSuggestPanel({
  open,
  onClose,
  codes,
  lgdError,
  lgdLoading,
  lgdMatches,
  onPickCandidate,
  scope = null,
  scopeResult = null,
  availableStates = [],
  onChangeScope,
}) {
  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const displayRows = useMemo(() => sortUnconfirmedFirst(codes), [codes])

  if (!open || typeof document === 'undefined') return null

  return createPortal(
    <div
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-black/35 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="lgd-preview-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose?.()
      }}
    >
      <div className="flex max-h-[min(720px,88vh)] w-full max-w-4xl flex-col overflow-hidden rounded-xl bg-surface shadow-dhara">
        <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0">
            <div className="flex min-w-0 items-center gap-2">
              <h2 id="lgd-preview-title" className="m-0 text-[16px] font-bold text-ink">
                LGD code suggestion
              </h2>
              <OfficialSourceLink source={officialClassificationSource({ configKey: 'lgd', name: 'LGD codes' })} />
            </div>
            <p className="m-0 mt-1 max-w-[36rem] text-[13px] leading-snug text-ink-soft">
              Kindly refer to the official source via the link above.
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

        <ScopeControl
          scope={scope}
          scopeResult={scopeResult}
          availableStates={availableStates}
          onChangeScope={onChangeScope}
          disabled={lgdLoading}
        />

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {lgdError && <div className="mb-3 text-[13px] text-[#b91c1c]">{lgdError}</div>}
          {lgdLoading && !lgdMatches && (
            <div className="text-[13px] text-ink-soft">Matching values to LGD hierarchy…</div>
          )}
          {lgdMatches && (
            <div className="overflow-x-auto rounded-lg border border-[#cfc6b4]">
              <table className="w-full min-w-[560px] table-fixed border-separate border-spacing-0 text-left">
                <thead>
                  <tr className="bg-[#F4EFE3] text-[11px] uppercase tracking-wide text-[#8E9398]">
                    <th className="w-[24%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">Value</th>
                    <th className="w-[14%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">Type</th>
                    <th className="w-[14%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">LGD code</th>
                    <th className="w-[48%] border-b border-[#d7cdb9] px-3 py-2.5 font-semibold">Name / hierarchy</th>
                  </tr>
                </thead>
                <tbody>
                  {displayRows.map((row) => {
                    const matchKey = String(row?.value || row?.code || '').trim()
                    const m = lgdMatches[matchKey] || lgdMatches[row.value]
                    const notFound = !m
                    const candidates = candidateList(m)
                    const multiPick = candidates.length > 1
                    const ambiguous = multiPick && (Boolean(m?.ambiguous) || !String(row.code || '').trim())
                    // Highlight steward pick from the row only so click-again can clear.
                    const selectedCode = String(row.code || '').trim()
                    return (
                      <tr
                        className={ambiguous ? 'bg-[#fff6e4]' : (notFound ? 'bg-[#f7f3ea]' : 'bg-white')}
                        key={row.value || row.code}
                      >
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top text-[13px] font-semibold leading-snug text-ink break-words">
                          {row.value}
                          {ambiguous && (
                            <div className="mt-1 text-[11px] font-semibold uppercase tracking-wide text-[#9a6700]">
                              Multiple LGD codes — pick one
                            </div>
                          )}
                          {notFound && (
                            <div className="mt-1 text-[11px] font-semibold uppercase tracking-wide text-ink-soft">
                              Not found
                            </div>
                          )}
                        </td>
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top text-[13px] font-medium capitalize text-ink">
                          {m ? String(m.entity_type || m.level || '').replaceAll('_', ' ') : '—'}
                        </td>
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top text-[13px] font-semibold tabular-nums text-ink">
                          {notFound ? '-' : (selectedCode || (!multiPick ? (m.lgd_code || m.code) : '') || '—')}
                        </td>
                        <td className="border-b border-[#f1ebdf] px-3 py-2.5 align-top">
                          <div className="text-[13px] font-semibold leading-snug text-ink break-words">
                            {notFound ? '-' : (selectedCode ? (m.name_english || m.title || '—') : (multiPick ? 'Choose a candidate' : (m.name_english || m.title || '—')))}
                          </div>
                          {m?.hierarchy && !multiPick && (
                            <div className="mt-1 text-[12px] leading-snug text-ink-soft break-words">
                              {m.hierarchy}
                            </div>
                          )}
                          {m && !multiPick && (
                            <div className="mt-0.5 text-[11.5px] leading-snug text-ink-soft">
                              {m.kind || m.confidence}
                              {m.auto_fill ? ' · auto-filled' : ' · review before using'}
                              {m.resolved_by ? ` · picked by ${m.resolved_by}` : ''}
                            </div>
                          )}
                          {multiPick && (
                            <div className="mt-2 flex flex-col gap-1.5">
                              {candidates.map((c) => {
                                const code = String(c.code || c.lgd_code || '').trim()
                                const picked = code && code === selectedCode
                                return (
                                  <button
                                    key={code}
                                    type="button"
                                    className={`rounded-md border px-2.5 py-2 text-left transition-colors ${
                                      picked
                                        ? 'border-teal bg-sage/60'
                                        : 'border-[#e6d7a8] bg-white hover:border-teal/50 hover:bg-sage/40'
                                    }`}
                                    onClick={() => onPickCandidate?.(row.value || row.code, c)}
                                    title={picked ? 'Click again to unselect' : undefined}
                                  >
                                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                                      <span className="text-[13px] font-semibold tabular-nums text-ink">
                                        {code}
                                      </span>
                                      <span className="text-[11.5px] font-medium capitalize text-ink-soft">
                                        {String(c.entity_type || '').replaceAll('_', ' ')}
                                        {picked ? ' · selected' : ''}
                                      </span>
                                    </div>
                                    <div className="mt-0.5 text-[12.5px] font-medium text-ink break-words">
                                      {c.name_english || c.title || '—'}
                                    </div>
                                    {c.hierarchy && (
                                      <div className="mt-0.5 text-[11.5px] leading-snug text-ink-soft break-words">
                                        {c.hierarchy}
                                      </div>
                                    )}
                                  </button>
                                )
                              })}
                            </div>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          {!lgdLoading && !lgdMatches && !lgdError && (
            <div className="text-[13px] text-ink-soft">
              Run Suggest LGD codes to generate a preview.
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  )
}
