'use client'

import { useEffect, useRef, useState } from 'react'
import {
  columnOffersClassificationSuggest,
  columnOffersLgdSuggest,
  isOccupationColumn,
  relatedAliasCount,
  standardsForSuggestPicker,
} from '../../../lib/classifyColumns'
import NcoSuggestPanel from './NcoSuggestPanel'
import LgdSuggestPanel from './LgdSuggestPanel'

const saveBtnClass = 'h-9 rounded-md border-0 px-4 text-[13px] font-semibold text-white transition-colors bg-teal hover:enabled:bg-teal-dark disabled:cursor-default disabled:bg-[#ece4d6] disabled:text-[#a49c8e]'
const fieldClass = 'box-border h-9 w-full min-w-0 border-0 bg-transparent px-2.5 font-sans text-[12.5px] text-ink focus:bg-white focus:outline focus:outline-2 focus:-outline-offset-2 focus:outline-teal'
const fieldMissingClass = 'box-border h-9 w-full min-w-0 border-0 bg-[#fff3d9] px-2.5 font-sans text-[12.5px] text-ink placeholder:text-[#a15c00]/70 focus:bg-[#fff0cc] focus:outline focus:outline-2 focus:-outline-offset-2 focus:outline-[#e6b86a]'
const colRule = 'border-r border-[#d7cdb9]'
const rowRule = 'border-b border-[#d7cdb9]'

/**
 * Active column's editable code/value/definition table and header actions.
 * NCO suggestions open in a preview modal via a small button beside Suggest.
 */
export default function CodeListEditor({
  column,
  codes,
  dirty,
  skipped = false,
  onUnskip,
  fillAiLoading,
  fillAiError,
  onFillAi,
  ncoLoading,
  ncoError,
  ncoRetrievalMode = '',
  ncoMatches,
  ncoStage = '',
  ncoProgress = null,
  ncoWaitingMessage = '',
  ncoPanelOpen,
  onSuggestNco,
  onStopWaitingNco,
  lgdLoading = false,
  lgdError = '',
  lgdMatches = null,
  lgdPanelOpen = false,
  onSuggestLgd,
  onPickLgdCandidate,
  lgdScope = null,
  lgdScopeResult = null,
  lgdAvailableStates = [],
  onChangeLgdScope,
  onConfirmNcoPicks,
  onClearNcoPick,
  onNcoPreviewClose,
  ncoPicks,
  onNcoPicksChange,
  onCodeFieldChange,
  onSave,
  highlightIncomplete = false,
  ncoNeedsStandard = false,
  onGoNcoSettings,
  classificationStandardName = 'NCO 2015',
  classificationStandards = [],
  selectedStandardId = null,
  onClassificationStandardChange,
}) {
  const occupation = isOccupationColumn(column.name)
  const classificationEligible = columnOffersClassificationSuggest(column.name, column)
  const pickerStandards = standardsForSuggestPicker(column, classificationStandards)
  // Require an explicit pick whenever more than one catalogue is offered.
  const needsCataloguePick = pickerStandards.length > 1
  const suggestLabel = `Suggest ${classificationStandardName || 'classification'} codes`
  const selectedStandard = (classificationStandards || []).find(
    (s) => selectedStandardId != null && Number(s.id) === Number(selectedStandardId),
  )
  const classificationStandardKey = String(selectedStandard?.config_key || '').trim()
  const geography = !skipped && columnOffersLgdSuggest(column)
  const showStandardPicker = classificationEligible && pickerStandards.length > 0
  const panelKey = `${column._metadataId || ''}:${column.name}`
  const [previewOpen, setPreviewOpen] = useState(false)
  const wasNcoLoading = useRef(false)
  const previewDismissedRef = useRef(false)

  const openPreview = () => {
    previewDismissedRef.current = false
    setPreviewOpen(true)
  }

  const closePreview = () => {
    previewDismissedRef.current = true
    setPreviewOpen(false)
  }

  const fieldFillCounts = (field) => {
    let filled = 0
    for (const row of codes || []) {
      if (String(row?.[field] ?? '').trim()) filled += 1
    }
    const total = (codes || []).length
    return { filled, notFilled: Math.max(0, total - filled) }
  }
  const codeCounts = fieldFillCounts('code')
  const definitionCounts = fieldFillCounts('definition')
  const fillLabel = (counts) => (
    `Filled: ${counts.filled}, Not filled: ${counts.notFilled}`
  )

  const canPreview = classificationEligible
    ? Boolean(ncoMatches || ncoNeedsStandard || ncoError || ncoLoading || ncoPanelOpen)
    : geography
      ? Boolean(lgdMatches || lgdError || lgdLoading || lgdPanelOpen)
      : false

  // Open on Suggest start/finish / needs Settings. A steward close stays closed
  // until Show results or a new Suggest, even if store sync refreshes matches.
  useEffect(() => {
    if (!classificationEligible) return
    if (previewDismissedRef.current) {
      wasNcoLoading.current = Boolean(ncoLoading)
      return
    }
    if (ncoNeedsStandard) {
      setPreviewOpen(true)
      return
    }
    if (ncoLoading) {
      setPreviewOpen(true)
    }
    if (wasNcoLoading.current && !ncoLoading && (ncoMatches || ncoError)) {
      setPreviewOpen(true)
    }
    wasNcoLoading.current = Boolean(ncoLoading)
  }, [classificationEligible, ncoNeedsStandard, ncoLoading, ncoMatches, ncoError])

  useEffect(() => {
    if (!geography) return
    if (previewDismissedRef.current) return
    if ((lgdMatches && !lgdLoading) || (lgdError && !lgdLoading)) {
      setPreviewOpen(true)
    }
  }, [geography, lgdMatches, lgdLoading, lgdError])

  useEffect(() => {
    previewDismissedRef.current = false
    setPreviewOpen(false)
  }, [panelKey])

  return (
    <div key={panelKey} className="dhara-group-panel">
      <div className="flex items-center justify-between gap-3 px-[18px] pb-2 pt-3.5">
        <div className="min-w-0">
          <span className="text-[16px] font-bold text-ink">{column.name}</span>
          {column.concept && column.concept !== column.name && (
            <span className="ml-2 text-[12.5px] text-ink-soft">{column.concept}</span>
          )}
          <div className="mt-0.5 text-[12px] text-ink-soft">
            {codes.length} values
            {relatedAliasCount(column) > 0
              ? ` · ${relatedAliasCount(column)} related in harmonisation`
              : column.note ? ` · ${column.note}` : ''}
            {skipped ? ' · skipped for code-definition assignment' : ''}
            {fillAiError ? ` · ${fillAiError}` : ''}
            {highlightIncomplete && !skipped ? ' · empty fields highlighted' : ''}
          </div>
        </div>
        <div className="flex flex-none flex-wrap items-center justify-end gap-2">
          {skipped ? (
            <button
              type="button"
              className="h-8 rounded-md border border-line bg-white px-3 text-[12.5px] font-semibold text-ink-soft transition-colors hover:border-teal/40 hover:text-teal-deep"
              onClick={onUnskip}
              title="Include this column again for code and definition assignment"
            >
              Unskip
            </button>
          ) : (
            <button
              type="button"
              className="h-8 rounded-md border-0 bg-teal px-3 text-[12.5px] font-semibold text-white transition-colors hover:enabled:bg-teal-dark disabled:cursor-default disabled:bg-[#ece4d6] disabled:text-[#a49c8e]"
              disabled={fillAiLoading || !codes.length}
              onClick={onFillAi}
              title="Fill definitions for this column (codes stay manual unless NCO matching fills them)"
            >
              {fillAiLoading ? 'Filling…' : 'Fill with AI'}
            </button>
          )}
          {!skipped && classificationEligible && (
            <>
              {showStandardPicker && (
                <label className="flex h-8 items-center gap-1.5 text-[12px] text-ink-soft">
                  <span className="sr-only">Classification standard</span>
                  <select
                    className={[
                      'h-8 min-w-[14rem] w-[min(18rem,42vw)] max-w-[20rem] cursor-pointer appearance-none rounded-md border-2 bg-[length:12px] bg-[right_0.65rem_center] bg-no-repeat pl-3 pr-8 text-[12.5px] font-semibold transition-colors focus:outline-none focus:ring-2 focus:ring-teal/30 disabled:cursor-default disabled:opacity-60',
                      // Prompt pick first: green highlight until a catalogue is chosen.
                      !selectedStandardId
                        ? 'border-green bg-sage/50 text-teal-deep shadow-[inset_0_0_0_1px_rgba(45,122,94,0.12)]'
                        : 'border-teal/45 bg-white text-ink hover:border-teal',
                    ].join(' ')}
                    style={{
                      backgroundImage:
                        "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8' fill='none'%3E%3Cpath d='M1 1.5L6 6.5L11 1.5' stroke='%232d7a5e' stroke-width='1.75' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E\")",
                    }}
                    value={selectedStandardId ?? ''}
                    disabled={ncoLoading || !onClassificationStandardChange}
                    onChange={(e) => onClassificationStandardChange?.(e.target.value)}
                    title={needsCataloguePick
                      ? 'Pick a catalogue before Suggest'
                      : 'Choose NCO or NIC catalogue for this column'}
                    aria-invalid={!selectedStandardId && needsCataloguePick ? true : undefined}
                  >
                    {needsCataloguePick && (
                      <option value="">Select classification code</option>
                    )}
                    {pickerStandards.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <button
                type="button"
                className="h-8 rounded-md border-0 bg-teal px-3 text-[12.5px] font-semibold text-white transition-colors hover:enabled:bg-teal-dark disabled:cursor-default disabled:bg-[#ece4d6] disabled:text-[#a49c8e]"
                disabled={ncoLoading || codes.length === 0 || (showStandardPicker && !selectedStandardId)}
                title={
                  showStandardPicker && !selectedStandardId
                    ? 'Select a catalogue first'
                    : undefined
                }
                onClick={() => {
                  previewDismissedRef.current = false
                  onSuggestNco?.()
                }}
              >
                {ncoLoading ? 'Matching…' : suggestLabel}
              </button>
              <button
                type="button"
                className="h-8 rounded-md border border-line bg-white px-2.5 text-[12px] font-semibold text-ink-soft transition-colors hover:border-teal/40 hover:text-teal-deep disabled:cursor-default disabled:opacity-45"
                disabled={!canPreview}
                title={canPreview ? 'Show suggestion results' : `Run ${suggestLabel} first`}
                onClick={openPreview}
              >
                Show results
              </button>
            </>
          )}
          {!skipped && geography && (
            <>
              <button
                type="button"
                className="h-8 rounded-md border-0 bg-teal px-3 text-[12.5px] font-semibold text-white transition-colors hover:enabled:bg-teal-dark disabled:cursor-default disabled:bg-[#ece4d6] disabled:text-[#a49c8e]"
                disabled={lgdLoading || codes.length === 0 || !onSuggestLgd}
                onClick={() => {
                  previewDismissedRef.current = false
                  onSuggestLgd?.()
                }}
              >
                {lgdLoading ? 'Matching…' : 'Suggest LGD codes'}
              </button>
              <button
                type="button"
                className="h-8 rounded-md border border-line bg-white px-2.5 text-[12px] font-semibold text-ink-soft transition-colors hover:border-teal/40 hover:text-teal-deep disabled:cursor-default disabled:opacity-45"
                disabled={!canPreview}
                title={canPreview ? 'Show suggestion results' : 'Run Suggest LGD codes first'}
                onClick={openPreview}
              >
                Show results
              </button>
            </>
          )}
        </div>
      </div>

      <div className="mx-[18px] mb-3 max-h-[min(360px,50vh)] overflow-auto rounded-md border border-[#cfc6b4]">
        <table className="w-full min-w-[520px] table-fixed border-separate border-spacing-0 text-left">
          <thead className="sticky top-0 z-[1]">
            <tr className="bg-[#F4EFE3] text-[11px] uppercase tracking-wide text-[#8E9398]">
              <th
                className={`w-[28%] ${rowRule} ${colRule} px-2.5 py-1.5 font-semibold`}
                title={fillLabel(codeCounts)}
              >
                <span className="flex flex-col items-start gap-0.5 leading-tight">
                  <span>Code</span>
                  <span className="font-semibold normal-case tracking-normal text-ink-soft">
                    ({fillLabel(codeCounts)})
                  </span>
                </span>
              </th>
              <th className={`w-[32%] ${rowRule} ${colRule} px-2.5 py-1.5 font-semibold`} title="From the data — not editable">
                <span className="flex flex-col items-start gap-0.5 leading-tight">
                  <span className="normal-case tracking-normal">{column.name}</span>
                  <span className="font-semibold normal-case tracking-normal text-[#c36637]">fixed</span>
                </span>
              </th>
              <th
                className={`w-[40%] ${rowRule} px-2.5 py-1.5 font-semibold`}
                title={fillLabel(definitionCounts)}
              >
                <span className="flex flex-col items-start gap-0.5 leading-tight">
                  <span>Definition</span>
                  <span className="font-semibold normal-case tracking-normal text-ink-soft">
                    ({fillLabel(definitionCounts)})
                  </span>
                </span>
              </th>
            </tr>
          </thead>
          <tbody>
            {codes.map((row, i) => {
              const missingCode = highlightIncomplete && !String(row.code || '').trim()
              const missingDefinition = highlightIncomplete && !String(row.definition || '').trim()
              const lgdMatch = geography ? lgdMatches?.[row.value] : null
              const lgdAmbiguous = Boolean(lgdMatch?.ambiguous) && Number(lgdMatch?.candidate_count || 0) > 1
              const ncoMatch = classificationEligible ? ncoMatches?.[row.value] : null
              const ncoChoiceCodes = new Set()
              if (ncoMatch?.code) ncoChoiceCodes.add(String(ncoMatch.code).trim())
              for (const c of ncoMatch?.candidates || []) {
                const code = String(c?.code || '').trim()
                if (code) ncoChoiceCodes.add(code)
              }
              for (const c of ncoMatch?.alternatives || []) {
                const code = String(c?.code || '').trim()
                if (code) ncoChoiceCodes.add(code)
              }
              const rowCode = String(row.code || '').trim()
              const ncoResolved = Boolean(ncoMatch)
                && (
                  ncoMatch.chosen
                  || ncoMatch.status === 'steward_pick'
                  || (rowCode !== '' && ncoChoiceCodes.has(rowCode))
                )
              const ncoAmbiguous = Boolean(ncoMatch)
                && ncoMatch.status !== 'not_an_occupation'
                && ncoChoiceCodes.size > 1
                && !ncoResolved
              const ncoNotOccupation = ncoMatch?.status === 'not_an_occupation'
              const multiPick = lgdAmbiguous || ncoAmbiguous
              return (
                <tr className={multiPick ? 'bg-[#fff6e4]' : (ncoNotOccupation ? 'bg-[#f7f3ea]' : 'bg-white')} key={i}>
                  <td className={`${rowRule} ${colRule} p-0 align-middle ${missingCode || multiPick ? 'bg-[#fff3d9]' : 'bg-white'}`}>
                    <input
                      className={missingCode || multiPick ? fieldMissingClass : fieldClass}
                      type="text"
                      value={row.code}
                      disabled={skipped}
                      readOnly={skipped}
                      onChange={(e) => onCodeFieldChange(i, 'code', e.target.value)}
                      title={
                        skipped
                          ? 'Column skipped — Unskip to edit'
                          : (ncoNotOccupation
                            ? 'Not an occupation'
                            : (lgdAmbiguous
                              ? 'Multiple LGD codes — open Show results to pick one'
                              : (ncoAmbiguous
                                ? 'Multiple NCO codes — open Show results to pick one'
                                : (row.code || (missingCode ? 'Code required' : '')))))
                      }
                      placeholder={
                        skipped
                          ? ''
                          : (ncoNotOccupation
                            ? 'Not an occupation'
                            : (multiPick ? 'Pick code' : (missingCode ? 'Code required' : '')))
                      }
                    />
                  </td>
                  <td className={`${rowRule} ${colRule} ${multiPick || ncoNotOccupation ? 'bg-[#fff6e4]' : 'bg-[#FBF7EF]'} px-2.5 py-2 align-middle text-[12.5px] font-medium leading-snug text-ink`} title="From the data — not editable">
                    <span className="line-clamp-2" title={row.value}>{row.value}</span>
                    {multiPick && (
                      <div className="mt-0.5 text-[10.5px] font-semibold uppercase tracking-wide text-[#9a6700]">
                        Multiple codes
                      </div>
                    )}
                    {ncoNotOccupation && (
                      <div className="mt-0.5 text-[10.5px] font-semibold uppercase tracking-wide text-ink-soft">
                        Not an occupation
                      </div>
                    )}
                    {row.in_current_data === false && (
                      <div
                        className="mt-0.5 text-[10.5px] font-semibold uppercase tracking-wide text-ink-soft"
                        title={row.origin === 'steward'
                          ? 'Added by a steward; not in the current table data'
                          : 'Origin unknown, review: not in the current table data'}
                      >
                        {row.origin === 'steward' ? 'Not in current data' : 'Origin unknown, review'}
                      </div>
                    )}
                  </td>
                  <td className={`${rowRule} p-0 align-middle ${missingDefinition ? 'bg-[#fff3d9]' : 'bg-white'}`}>
                    <input
                      className={missingDefinition ? fieldMissingClass : fieldClass}
                      type="text"
                      value={row.definition}
                      disabled={skipped}
                      readOnly={skipped}
                      onChange={(e) => onCodeFieldChange(i, 'definition', e.target.value)}
                      title={skipped ? 'Column skipped — Unskip to edit' : (row.definition || (missingDefinition ? 'Definition required' : ''))}
                      placeholder={skipped ? '' : (missingDefinition ? 'Definition required' : '')}
                    />
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="flex items-center justify-between gap-3 px-[18px] pb-3.5 pt-1">
        <span className="text-[12.5px] text-ink-soft">
          {skipped
            ? 'This column is skipped for code-definition assignment. Unskip to edit.'
            : 'Code and definition can be edited. Values come from the data and stay fixed.'}
        </span>
        <button className={saveBtnClass} disabled={skipped || !dirty} onClick={onSave}>Save changes</button>
      </div>

      {classificationEligible && (
        <NcoSuggestPanel
          open={previewOpen}
          onClose={() => {
            closePreview()
            onNcoPreviewClose?.()
          }}
          codes={codes}
          ncoError={ncoError}
          ncoRetrievalMode={ncoRetrievalMode}
          ncoLoading={ncoLoading}
          ncoMatches={ncoMatches}
          ncoStage={ncoStage}
          ncoProgress={ncoProgress}
          ncoWaitingMessage={ncoWaitingMessage}
          needsStandard={ncoNeedsStandard}
          onGoSettings={onGoNcoSettings}
          onFillAiFallback={onFillAi}
          fillAiLoading={fillAiLoading}
          classificationStandardName={classificationStandardName}
          classificationStandardKey={classificationStandardKey}
          restoredPicks={ncoPicks}
          onPicksChange={onNcoPicksChange}
          onConfirmPicks={(picks) => {
            // Close before parent match updates so the auto-open effect cannot reopen.
            closePreview()
            onNcoPreviewClose?.()
            onConfirmNcoPicks?.(picks)
          }}
          onClearPick={onClearNcoPick}
          onStopWaiting={onStopWaitingNco}
          showStopWaiting={Boolean(ncoLoading && onStopWaitingNco)}
        />
      )}
      {geography && (
        <LgdSuggestPanel
          open={previewOpen}
          onClose={closePreview}
          codes={codes}
          lgdError={lgdError}
          lgdLoading={lgdLoading}
          lgdMatches={lgdMatches}
          onPickCandidate={onPickLgdCandidate}
          scope={lgdScope}
          scopeResult={lgdScopeResult}
          availableStates={lgdAvailableStates}
          onChangeScope={onChangeLgdScope}
        />
      )}
    </div>
  )
}
