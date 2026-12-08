'use client'

import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import Button from '../ui/Button'
import {
  UNIT_LABELS,
  describeRebase,
  rebaseTableEdit,
  resolveRebaseConflicts,
} from '../../lib/reviewTableSync'

const PREVIEW_ROWS = 8
const ALL_UNITS = [
  'title',
  'columns',
  'body',
  'classification',
  'human_review_needed',
  'human_review_reason',
  'semantic_status',
]

function columnNames(t) {
  return (t?.columns || []).map((c) => (typeof c === 'string' ? c : (c?.name ?? '')))
}

function UnitPreview({ unit, table }) {
  if (unit === 'body' || unit === 'columns') {
    const cols = columnNames(table)
    const rows = (table?.rows || []).slice(0, unit === 'body' ? PREVIEW_ROWS : 0)
    return (
      <div className="max-h-[220px] overflow-auto rounded border border-line">
        <table className="w-full border-collapse text-[11.5px]">
          <thead>
            <tr className="bg-[#F4EFE3]">
              {cols.map((c, i) => (
                <th key={i} className="border-b border-line px-1.5 py-1 text-left font-semibold">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {(Array.isArray(r) ? r : []).map((cell, j) => (
                  <td key={j} className="border-b border-line px-1.5 py-1 align-top">{String(cell ?? '')}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {unit === 'body' && (table?.rows || []).length > PREVIEW_ROWS && (
          <div className="px-1.5 py-1 text-[11px] text-ink-soft">
            …{(table.rows.length - PREVIEW_ROWS)} more rows
          </div>
        )}
      </div>
    )
  }
  const value = table?.[unit]
  const text = value == null || value === ''
    ? '(empty)'
    : (typeof value === 'object' ? JSON.stringify(value) : String(value))
  return <div className="rounded border border-line px-2 py-1.5 text-[12.5px] text-ink">{text}</div>
}

function SideBySide({ unit, server, local, choice, onChoose }) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="text-[13px] font-semibold text-ink">{UNIT_LABELS[unit] || unit}</div>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {[['server', 'Saved version', server], ['local', 'Your version', local]].map(([side, label, t]) => (
          <label
            key={side}
            className={`flex cursor-pointer flex-col gap-1 rounded-md border p-2 ${choice === side ? 'border-teal bg-[#eef7f6]' : 'border-line'}`}
          >
            {onChoose ? (
              <span className="flex items-center gap-1.5 text-[12px] font-semibold text-ink">
                <input
                  type="radio"
                  name={`unit-${unit}`}
                  checked={choice === side}
                  onChange={() => onChoose(side)}
                />
                {label}
              </span>
            ) : (
              <span className="text-[12px] font-semibold text-ink">{label}</span>
            )}
            <UnitPreview unit={unit} table={t} />
          </label>
        ))}
      </div>
    </div>
  )
}

/**
 * 409 revision_conflict prompt: Reload, or Merge my changes (three-way rebase
 * with confirmation / per-unit choices). Without a base, Merge is disabled and
 * "Replace with my version" shows the full comparison first.
 */
export default function ReviewConflictDialog({ conflict, onReload, onSend }) {
  const [mounted, setMounted] = useState(false)
  const [stage, setStage] = useState('choose')
  const [choices, setChoices] = useState({})
  useEffect(() => { setMounted(true) }, [])

  const { base, local, server } = conflict || {}
  const rebase = useMemo(() => rebaseTableEdit(base, local, server), [base, local, server])
  const summary = useMemo(
    () => (rebase.canMerge ? describeRebase(base, local, server) : { yours: [], kept: [] }),
    [rebase, base, local, server],
  )
  const coupled = rebase.conflicts.includes('columns') && rebase.conflicts.includes('body')
  const conflictUnits = coupled
    ? [...rebase.conflicts.filter((u) => u !== 'columns')]
    : rebase.conflicts
  const resolved = rebase.canMerge
    ? resolveRebaseConflicts(rebase, local, server, choices)
    : null

  if (!mounted || !conflict) return null

  let content
  if (stage === 'choose') {
    content = (
      <>
        <div className="text-[16px] font-bold text-ink">This table was saved elsewhere</div>
        <p className="text-[13px] leading-snug text-ink-soft">
          Another tab saved this table after you opened it. Nothing has been overwritten.
          Reload to take the saved version, or merge your changes on top of it.
        </p>
        {!rebase.canMerge && (
          <p className="text-[12.5px] leading-snug text-ink-soft">
            Merge is not available because the version you started from is no longer known here.
          </p>
        )}
        <div className="flex flex-wrap items-center justify-end gap-2.5">
          <Button variant="secondary" size="sm" onClick={onReload}>Reload</Button>
          {rebase.canMerge ? (
            <Button variant="primary" size="sm" onClick={() => setStage('merge')}>
              Merge my changes
            </Button>
          ) : (
            <Button variant="primary" size="sm" onClick={() => setStage('replace')}>
              Replace with my version
            </Button>
          )}
        </div>
      </>
    )
  } else if (stage === 'merge') {
    content = (
      <>
        <div className="text-[16px] font-bold text-ink">Merge your changes</div>
        {conflictUnits.length === 0 ? (
          <div className="text-[13px] leading-snug text-ink-soft">
            <div>
              <span className="font-semibold text-ink">Your changes: </span>
              {summary.yours.length ? summary.yours.map((u) => UNIT_LABELS[u] || u).join(', ') : 'none'}
            </div>
            <div>
              <span className="font-semibold text-ink">Kept from the other save: </span>
              {summary.kept.length ? summary.kept.map((u) => UNIT_LABELS[u] || u).join(', ') : 'none'}
            </div>
          </div>
        ) : (
          <div className="flex max-h-[60vh] flex-col gap-3 overflow-auto">
            <p className="text-[13px] leading-snug text-ink-soft">
              Both versions changed these parts. Choose which one to keep for each.
            </p>
            {conflictUnits.map((unit) => (
              <SideBySide
                key={unit}
                unit={unit}
                server={server}
                local={local}
                choice={choices[unit]}
                onChoose={(side) => setChoices((prev) => ({ ...prev, [unit]: side }))}
              />
            ))}
          </div>
        )}
        <div className="flex items-center justify-end gap-2.5">
          <Button variant="secondary" size="sm" onClick={() => setStage('choose')}>Back</Button>
          <Button
            variant="primary"
            size="sm"
            disabled={!resolved}
            onClick={() => resolved && onSend(resolved)}
          >
            Apply
          </Button>
        </div>
      </>
    )
  } else {
    content = (
      <>
        <div className="text-[16px] font-bold text-ink">Replace the saved table?</div>
        <p className="text-[13px] leading-snug text-ink-soft">
          This replaces the saved table with your version. Compare every part below first.
        </p>
        <div className="flex max-h-[60vh] flex-col gap-3 overflow-auto">
          {ALL_UNITS.map((unit) => (
            <SideBySide key={unit} unit={unit} server={server} local={local} />
          ))}
        </div>
        <div className="flex items-center justify-end gap-2.5">
          <Button variant="secondary" size="sm" onClick={() => setStage('choose')}>Back</Button>
          <Button variant="primary" size="sm" onClick={() => onSend(local)}>
            Replace with my version
          </Button>
        </div>
      </>
    )
  }

  return createPortal(
    <div
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-[rgba(16,64,63,0.52)] p-5"
      role="alertdialog"
      aria-modal="true"
    >
      <div className="flex w-full max-w-[760px] flex-col gap-3.5 rounded-xl border border-line bg-white p-5 shadow-[0_16px_40px_rgba(16,64,63,0.18)]">
        {content}
      </div>
    </div>,
    document.body,
  )
}
