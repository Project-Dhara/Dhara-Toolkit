'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowRight } from 'lucide-react'
import { useRouter } from 'next/navigation'
import { withAuthHeaders } from '../../lib/auth'
import { withLlmKeyHeaders } from '../../lib/llmKey'
import {
  classificationMatchFallback,
  formatApiErrorDetail,
} from '../../lib/apiErrorDetail'
import { useApp } from '../../context/AppContext'
import {
  applyStaleSuggestSelection,
  columnOffersClassificationSuggest,
  columnOffersLgdSuggest,
  lgdFlagsFromNameHits,
  isOccupationColumn,
  isStandardCode,
  standardsForSuggestPicker,
  rowMapped,
  cloneCodeRows,
  collapseEquivalentColumns,
  flattenForHarmonise,
  clubHarmoniseEntries,
  isSuggestCatalogueMarker,
  normalizeSuggestStandard,
  resolveSuggestStandardForSave,
  stampSuggestStandard,
  winningSuggestStandard,
} from '../../lib/classifyColumns'
import {
  clearClassifyDraft,
  loadClassifyDraft,
  metadataIdsMatch,
  overlayClassifyDraft,
  saveClassifyDraft,
} from '../../lib/classifyDraft'
import {
  beginSuggest,
  clearSuggestPicks,
  discardSuggestColumn,
  dropStaleCatalogueMatches,
  getSuggestEpoch,
  getSuggestSnapshot,
  overlaySuggestSession,
  resumeDesktopJobs,
  setLiveSuggestScope,
  setSuggestMatches,
  setSuggestModal,
  setSuggestPicks,
  startDockerSuggest,
  stopWaitingSuggest,
  subscribeSuggestSession,
} from '../../lib/suggestSession'
import { suggestCaptureIsCurrent, syncColumnMatches } from '../../lib/suggestReload'
import Button from '../ui/Button'
import ColumnChipGrid from './classify/ColumnChipGrid'
import CodeListEditor from './classify/CodeListEditor'
import HarmonisePanel from './classify/HarmonisePanel'

// The classified columns (name/concept/note + code list) come from the real
// metadata-excel classification sheets, fetched below — see
// backend/catalogue/classifications.py::get_metadata_group_classifications and
// backend/metadata/metadata_excel.py::parse_classifications. Code and
// definition are editable (a steward may want to rename/annotate them);
// value is what was actually found in the source data, so it stays fixed.
//
// Pure column-collapsing/aliasing helpers live in ../lib/classifyColumns.js.

/** Synthetic Classify chip for place names found in table titles (marriage stacks). */
const TITLE_PLACES_COLUMN = 'District'

function ConfirmDialog({ title, body, onCancel, onContinue, continueLabel = 'Continue anyway' }) {
  if (typeof document === 'undefined') return null
  return createPortal(
    <div className="fixed inset-0 z-[1100] flex items-center justify-center bg-black/35 p-4" role="dialog" aria-modal="true">
      <div className="flex max-h-[min(560px,85vh)] w-full max-w-lg flex-col gap-3.5 rounded-xl bg-surface p-5 shadow-dhara">
        <div className="text-[16px] font-bold text-ink">{title}</div>
        <div className="min-h-0 overflow-y-auto text-[14px] leading-snug text-ink-soft">{body}</div>
        <div className="flex flex-none items-center justify-end gap-2.5">
          <Button variant="secondary" onClick={onCancel}>Go back</Button>
          <Button variant="primary" onClick={onContinue}>{continueLabel}</Button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

/** Harmonise club is covered by classification-page column skip. */
function clubSkippedByClassify(club, skippedSet) {
  if (!skippedSet || skippedSet.size === 0 || !club) return false
  if (skippedSet.has(club.sourceName) || skippedSet.has(club.name)) return true
  const members = club.members || []
  if (!members.length) return false
  return members.every((m) => skippedSet.has(m.name) || skippedSet.has(m.sourceName))
}

/** Mark harmonise clubs covered by classification skip; clear skip for clubs no longer covered. */
function mergeClassifySkipsIntoRuleState(prevRule, clubs, skippedSet, { clearUncovered = false } = {}) {
  const next = { ...prevRule }
  for (const club of clubs || []) {
    if (clubSkippedByClassify(club, skippedSet)) {
      next[club.id] = 'skip'
    } else if (clearUncovered && next[club.id] === 'skip') {
      delete next[club.id]
    }
  }
  return next
}

export default function Classify({
  metadataIds,
  datasetLabel,
  phase = 'classification',
  hasKey = false,
  onGoSettings,
  onPhaseChange,
  onClassificationCompleteChange,
  onRegisterGoToHarmonisation,
  onContinue,
}) {
  const { keySaved } = useApp()
  const router = useRouter()
  const hasLlmKey = hasKey || keySaved
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [classifiedColumns, setClassifiedColumns] = useState([])
  const [selectedCol, setSelectedCol] = useState(null)
  const [columnCodes, setColumnCodes] = useState({})
  const [savedCodes, setSavedCodes] = useState({})
  const [saving, setSaving] = useState(false)
  const [openRule, setOpenRule] = useState(null)
  const [ruleState, setRuleState] = useState({}) // harmonise entry id -> 'skip' | undefined
  const [aliasVerified, setAliasVerified] = useState({})
  const [harmRows, setHarmRows] = useState({})
  const [harmDirty, setHarmDirty] = useState({})
  /** Column names skipped for code/definition assignment on the classification page. */
  const [skippedColumns, setSkippedColumns] = useState(() => new Set())
  /** Place names mined from published table titles (e.g. Report — West). */
  const [titlePlaceNames, setTitlePlaceNames] = useState([])
  const [titlePlaceNameHits, setTitlePlaceNameHits] = useState({})
  /** Per metadata group: title-place labels (for filtered District LGD fan-out). */
  const [titlePlacesByGroup, setTitlePlacesByGroup] = useState({})
  const [titlePlacesMetaId, setTitlePlacesMetaId] = useState(null)
  const [titlePlacesDismissed, setTitlePlacesDismissed] = useState(false)
  const [titlePlacesLgdLoading, setTitlePlacesLgdLoading] = useState(false)
  const [titlePlacesLgdError, setTitlePlacesLgdError] = useState('')
  const [ncoMatchesByCol, setNcoMatchesByCol] = useState({})
  const [ncoLoading, setNcoLoading] = useState(false)
  const [ncoError, setNcoError] = useState('')
  const [ncoRetrievalMode, setNcoRetrievalMode] = useState('')
  const [ncoPanelOpen, setNcoPanelOpen] = useState(false)
  const [ncoStandardReady, setNcoStandardReady] = useState(false)
  const [classificationStandards, setClassificationStandards] = useState([])
  // null until the standards list has loaded; hydration must not judge
  // restored Suggest results against an empty placeholder list.
  const loadedStandardsRef = useRef(null)
  const [columnStandardId, setColumnStandardId] = useState({})
  const [suggestionSourceStandardId, setSuggestionSourceStandardId] = useState({})
  const [columnSuggestMarker, setColumnSuggestMarker] = useState({})
  const [classificationStandardName, setClassificationStandardName] = useState('NCO 2015')
  const [ncoNeedsStandard, setNcoNeedsStandard] = useState(false)

  const usableStandards = useMemo(() => {
    const list = (classificationStandards || []).filter((s) => !s.activation_blocked)
    const rank = (name) => {
      const n = String(name || '').toLowerCase()
      if (/nco/.test(n)) return 0
      if (/nic\s*2008/.test(n)) return 1
      if (/nic\s*2025/.test(n)) return 2
      if (/nic/.test(n)) return 3
      return 9
    }
    return [...list].sort((a, b) => rank(a.name) - rank(b.name) || String(a.name).localeCompare(String(b.name)))
  }, [classificationStandards])

  const columnByName = (colName) => (
    (classifiedColumns || []).find((c) => c.name === colName) || null
  )

  const defaultStandardForColumn = (colName) => {
    const col = columnByName(colName)
    const offered = standardsForSuggestPicker(col, usableStandards)
    if (offered.length === 1) return offered[0]
    // Multi-catalogue (occupation columns offer NCO+NICs): steward must pick.
    if (offered.length > 1) return null
    return null
  }

  const standardIdForColumn = (colName) => {
    const existing = columnStandardId[colName]
    const col = columnByName(colName)
    const offered = standardsForSuggestPicker(col, usableStandards)
    const allowed = offered.length
      ? new Set(offered.map((s) => Number(s.id)))
      : null
    if (
      existing != null
      && usableStandards.some((s) => Number(s.id) === Number(existing))
      && (!allowed || allowed.has(Number(existing)))
    ) {
      return Number(existing)
    }
    const def = defaultStandardForColumn(colName)
    return def ? Number(def.id) : null
  }

  const standardNameForId = (id) => {
    const hit = usableStandards.find((s) => Number(s.id) === Number(id))
    // Empty when unknown — callers fall back to classificationStandardName state.
    // Never return the literal "classification" (shows as a broken modal title).
    return hit?.name || ''
  }

  const standardKeyForId = (id) => {
    const hit = (classificationStandards || []).find((s) => Number(s.id) === Number(id))
      || usableStandards.find((s) => Number(s.id) === Number(id))
    const fromKey = normalizeSuggestStandard(hit?.config_key)
    if (fromKey && fromKey !== 'manual') return fromKey
    const name = String(hit?.name || '')
    if (/nco/i.test(name)) return 'nco_2015'
    if (/nic\s*2025/i.test(name)) return 'nic_2025'
    if (/nic/i.test(name)) return 'nic_2008'
    return ''
  }

  const rememberSuggestMarker = (colName, marker) => {
    const key = normalizeSuggestStandard(marker)
    if (!colName || !isSuggestCatalogueMarker(key)) return
    setColumnSuggestMarker((prev) => (
      prev[colName] === key ? prev : { ...prev, [colName]: key }
    ))
  }
  const [ncoStage, setNcoStage] = useState('')
  const [ncoProgress, setNcoProgress] = useState(null)
  const [ncoWaitingMessage, setNcoWaitingMessage] = useState('')
  const [ncoJobId, setNcoJobId] = useState('')
  const [ncoAttachToken, setNcoAttachToken] = useState('')
  const [classifyHydrated, setClassifyHydrated] = useState(false)
  const ncoPollRef = useRef(null)
  const ncoBudgetRef = useRef({ startedAt: 0, maxWaitSec: 600, claimed: false })
  const draftFlushRef = useRef({})
  const appliedSuggestRef = useRef({})
  // True from Suggest click until beginSuggest. Session sync must not restore
  // the previous result or clear loading during that gap.
  const suggestStartRef = useRef(false)

  const ncoSessionKey = (col) => `dhara:nco-job:${col || ''}`

  const clearNcoPoll = () => {
    if (ncoPollRef.current) {
      clearTimeout(ncoPollRef.current)
      ncoPollRef.current = null
    }
  }

  const metadataIdList = () => (
    Array.isArray(metadataIds) ? metadataIds.filter(Boolean) : [metadataIds].filter(Boolean)
  )

  const restoreStartingMatches = (colName) => {
    suggestStartRef.current = false
    const ids = metadataIdList()
    const state = colName ? getSuggestSnapshot(ids).columns?.[colName] : null
    if (colName && state?.matches) {
      setNcoMatchesByCol((prev) => syncColumnMatches(prev, colName, state))
    }
  }

  const stopWaitingNco = () => {
    const ids = metadataIdList()
    const snap = getSuggestSnapshot(ids)
    const colName = selectedCol
    const col = colName ? snap.columns?.[colName] : null
    suggestStartRef.current = false
    clearNcoPoll()
    stopWaitingSuggest({
      metadataIds: ids,
      column: colName,
      generation: col?.generation || 0,
      epoch: getSuggestEpoch(),
    }, {
      authInit: withAuthHeaders(),
    })
    setNcoLoading(false)
    setNcoStage('')
    setNcoWaitingMessage('')
    setNcoJobId('')
    setNcoAttachToken('')
  }

  const applyNcoMatches = (occName, data, generation = null) => {
    const matches = data.matches || {}
    // Keep mode internal for any future use; never surface keyword/semantic to users.
    const mode = data.retrieval_mode === 'semantic' ? 'semantic' : 'keyword-only'
    const ids = Array.isArray(metadataIds) ? metadataIds.filter(Boolean) : [metadataIds].filter(Boolean)
    if (generation != null && !setSuggestMatches(ids, occName, matches, mode, generation)) return
    setNcoRetrievalMode(mode)
    setNcoMatchesByCol((prev) => ({ ...prev, [occName]: matches }))
    if (generation == null) setSuggestMatches(ids, occName, matches, mode)
    const col = columnByName(occName)
    if (!columnOffersClassificationSuggest(occName, col)) return
    const rows = columnCodes[occName] || []
    const isAggregateValue = (v) => {
      const s = String(v || '').trim().toLowerCase().replace(/\s+/g, ' ')
      return /^(all|total|grand total|sub ?total|overall|sum)(\s+(occupations|categories|workers|persons|people))?$/.test(s)
    }
    const nextRows = rows.map((row) => {
      if (isAggregateValue(row.value)) {
        return { ...row, code: '-', definition: '-' }
      }
      const m = matches[row.value]
      if (!m || m.status === 'not_an_occupation') {
        const def = m?.reason
          ? String(m.reason)
          : (m?.status === 'not_an_occupation' ? 'Not an occupation' : '-')
        return { ...row, code: '-', definition: def }
      }
      if (m.status === 'unmatched') {
        return {
          ...row,
          code: '-',
          definition: m.reason != null && m.reason !== '' ? String(m.reason) : '-',
        }
      }
      // Multi-choice / needs_review: leave blank for Confirm — do not invent '-'.
      if (!m.auto_fill) return row
      if (m.code == null || m.code === '') {
        return {
          ...row,
          code: '-',
          definition: m.reason != null && m.reason !== '' ? String(m.reason) : '-',
        }
      }
      const code = String(m.code).trim()
      if (!isStandardCode(code)) {
        return {
          ...row,
          code: '-',
          definition: m.reason != null && m.reason !== '' ? String(m.reason) : '-',
        }
      }
      return {
        ...row,
        code,
        definition: m.title != null && m.title !== '' ? String(m.title) : row.definition,
      }
    })
    const suggestKey = standardKeyForId(
      suggestionSourceStandardId[occName] ?? standardIdForColumn(occName),
    )
    const stampedRows = isSuggestCatalogueMarker(suggestKey)
      ? stampSuggestStandard(nextRows, suggestKey)
      : nextRows
    if (isSuggestCatalogueMarker(suggestKey)) rememberSuggestMarker(occName, suggestKey)
    setColumnCodes((prev) => ({ ...prev, [occName]: stampedRows }))
    setAliasVerified((prev) => {
      const next = { ...prev }
      delete next[`club:${occName}`]
      flattenForHarmonise(classifiedColumns)
        .filter((e) => e.sourceName === occName)
        .forEach((e) => { delete next[e.id] })
      return next
    })
    setHarmDirty((prev) => {
      const next = { ...prev }
      delete next[`club:${occName}`]
      flattenForHarmonise(classifiedColumns)
        .filter((e) => e.sourceName === occName)
        .forEach((e) => { delete next[e.id] })
      return next
    })
  }
  const [lgdMatchesByCol, setLgdMatchesByCol] = useState({})
  const [lgdLoading, setLgdLoading] = useState(false)
  const [lgdError, setLgdError] = useState('')
  const [lgdPanelOpen, setLgdPanelOpen] = useState(false)
  // "Match within" per column: requested scope ({ mode, states }) and the
  // scope the server used (with Auto's detected states and summary).
  const [lgdScopeByCol, setLgdScopeByCol] = useState({})
  const [lgdScopeResultByCol, setLgdScopeResultByCol] = useState({})
  const [lgdAvailableStates, setLgdAvailableStates] = useState([])
  const [fillAiLoading, setFillAiLoading] = useState(false)
  const [fillAllAiLoading, setFillAllAiLoading] = useState(false)
  const [fillAiError, setFillAiError] = useState('')
  const [publishing, setPublishing] = useState(false)
  const [publishError, setPublishError] = useState('')
  const [publishConfirm, setPublishConfirm] = useState(null)
  const [harmoniseConfirm, setHarmoniseConfirm] = useState(null)
  const [highlightIncomplete, setHighlightIncomplete] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetch('/api/catalogue/classification-standards', withAuthHeaders())
      .then(async (res) => {
        const data = await res.json().catch(() => ({}))
        if (!res.ok) throw new Error(data.detail || 'Failed to load standards')
        return Array.isArray(data.standards) ? data.standards : []
      })
      .then((standards) => {
        if (cancelled) return
        loadedStandardsRef.current = standards
        setClassificationStandards(standards)
        const usable = standards.filter((s) => !s.activation_blocked)
        setNcoStandardReady(usable.length > 0)
        const selected = standards.find((s) => s.is_selected) || usable[0]
        if (selected?.name) setClassificationStandardName(selected.name)
      })
      .catch(() => {
        if (!cancelled) {
          setNcoStandardReady(false)
          setClassificationStandards([])
        }
      })
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    const ids = Array.isArray(metadataIds) ? metadataIds.filter(Boolean) : [metadataIds].filter(Boolean)
    let cancelled = false
    setClassifyHydrated(false)
    setLoading(true)
    setLoadError('')

    const loadFromGroups = () => Promise.all(ids.map((id) =>
      fetch(`/api/catalogue/metadata-groups/${encodeURIComponent(id)}/classifications`, withAuthHeaders())
        .then(async (res) => {
          if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Failed to load classifications' }))
            const detail = err.detail
            const msg = typeof detail === 'string'
              ? detail
              : (Array.isArray(detail) ? detail.map((d) => d.msg || d).join('; ') : 'Failed to load classifications')
            throw new Error(msg)
          }
          return res.json()
        })
        .then((data) => ({
          columns: (data.columns || []).map((c) => ({ ...c, _metadataId: id })),
          places: Array.isArray(data.title_place_names) ? data.title_place_names : [],
          nameHits: data.title_place_name_hits && typeof data.title_place_name_hits === 'object'
            ? data.title_place_name_hits
            : {},
          metadataId: id,
        }))
        .catch((e) => {
          // One bad group should not blank the whole Classify step when others work.
          console.warn('classifications load failed for', id, e)
          return { columns: [], places: [], nameHits: {}, metadataId: id }
        })
    )).then((perGroup) => {
      const columns = perGroup.flatMap((g) => g.columns || [])
      const places = []
      const seen = new Set()
      const placesByGroup = {}
      const nameHits = {}
      for (const g of perGroup) {
        const mid = g.metadataId
        const groupPlaces = []
        const groupSeen = new Set()
        const groupHits = g.nameHits && typeof g.nameHits === 'object' ? g.nameHits : {}
        for (const [rawKey, hit] of Object.entries(groupHits)) {
          const key = String(rawKey || '').trim().toLowerCase()
          if (!key) continue
          nameHits[key] = Boolean(nameHits[key] || hit)
        }
        for (const p of g.places || []) {
          const trimmed = String(p || '').trim()
          const key = trimmed.toLowerCase()
          if (!key) continue
          if (!groupSeen.has(key)) {
            groupSeen.add(key)
            groupPlaces.push(trimmed)
          }
          if (!seen.has(key)) {
            seen.add(key)
            places.push(trimmed)
          }
        }
        if (mid && groupPlaces.length) placesByGroup[mid] = groupPlaces
      }
      const primaryMeta = perGroup.find((g) => (g.places || []).length)?.metadataId
        || perGroup[0]?.metadataId
        || ids[0]
        || null
      return { columns, places, placesByGroup, primaryMeta, nameHits }
    })

    const loadRecent = () =>
      fetch('/api/catalogue/classifications/recent', withAuthHeaders())
        .then(async (res) => {
          if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Failed to load classifications' }))
            throw new Error(err.detail || 'Failed to load classifications')
          }
          return res.json()
        })
        .then((data) => ({ columns: data.columns || [], places: [], primaryMeta: null }))

    const apply = (payload) => {
      if (cancelled) return
      const raw = Array.isArray(payload) ? payload : (payload?.columns || [])
      const places = Array.isArray(payload) ? [] : (payload?.places || [])
      const placesByGroup = Array.isArray(payload) ? {} : (payload?.placesByGroup || {})
      const primaryMeta = Array.isArray(payload) ? null : (payload?.primaryMeta || null)
      const nameHits = Array.isArray(payload) ? {} : (payload?.nameHits || {})
      const columns = collapseEquivalentColumns(raw)
      setTitlePlaceNames(places)
      setTitlePlaceNameHits(nameHits && typeof nameHits === 'object' ? nameHits : {})
      setTitlePlacesByGroup(placesByGroup && typeof placesByGroup === 'object' ? placesByGroup : {})
      setTitlePlacesMetaId(primaryMeta)
      setTitlePlacesDismissed(false)
      setTitlePlacesLgdError('')
      const serverCodes = Object.fromEntries(columns.map((c) => [c.name, cloneCodeRows(c.codes)]))
      let nextSelected = columns[0]?.name ?? null
      let nextCodes = serverCodes
      let nextNco = {}
      let nextLgd = {}
      let nextAlias = {}
      let nextHarmDirty = {}
      let nextRule = {}
      let nextOpenRule = null
      let nextSkipped = []
      let nextColStd = {}
      let nextSuggestSource = {}
      let nextSuggestMarker = {}
      const nextHarm = {}
      clubHarmoniseEntries(columns).forEach((club) => {
        nextHarm[club.id] = cloneCodeRows(serverCodes[club.sourceName] || club.column?.codes)
      })

      // Server state first, then overlay a matching draft (never the reverse).
      const draft = loadClassifyDraft()
      if (draft && metadataIdsMatch(draft.metadataIds, ids)) {
        const over = overlayClassifyDraft({
          selectedCol: nextSelected,
          columnCodes: nextCodes,
          ncoMatchesByCol: nextNco,
          lgdMatchesByCol: nextLgd,
          harmRows: nextHarm,
          harmDirty: nextHarmDirty,
          aliasVerified: nextAlias,
          ruleState: nextRule,
          openRule: nextOpenRule,
          skippedColumns: nextSkipped,
          columnStandardId: nextColStd,
          suggestionSourceStandardId: nextSuggestSource,
          columnSuggestMarker: nextSuggestMarker,
        }, draft, ids)
        if (over) {
          nextSelected = over.selectedCol
          nextCodes = over.columnCodes
          nextNco = over.ncoMatchesByCol
          nextLgd = over.lgdMatchesByCol
          Object.assign(nextHarm, over.harmRows || {})
          nextHarmDirty = over.harmDirty
          nextAlias = over.aliasVerified
          nextRule = over.ruleState
          nextOpenRule = over.openRule
          nextSkipped = over.skippedColumns || []
          nextColStd = over.columnStandardId || nextColStd
          nextSuggestSource = over.suggestionSourceStandardId || nextSuggestSource
          nextSuggestMarker = over.columnSuggestMarker || nextSuggestMarker
        }
      } else if (draft) {
        clearClassifyDraft()
      }

      // Suggest session overlay after the classify draft, before stale cleanup.
      setLiveSuggestScope(ids)
      const sessionOver = overlaySuggestSession({
        ncoMatchesByCol: nextNco,
        columnCodes: nextCodes,
        columnStandardId: nextColStd,
      }, ids, loadedStandardsRef.current)
      nextNco = sessionOver.ncoMatchesByCol || nextNco

      // Stale probe selection: clear suggestion pick + unconfirmed matches only.
      // Confirmed codes/definitions in nextCodes are preserved. Skipped until the
      // standards list has loaded; the standards-readiness effect runs it then.
      const usableNow = (loadedStandardsRef.current || []).filter((s) => !s.activation_blocked)
      if (loadedStandardsRef.current) columns.forEach((col) => {
        const adj = applyStaleSuggestSelection({
          column: col,
          columnStandardId: nextColStd,
          suggestionSourceStandardId: nextSuggestSource,
          ncoMatchesByCol: nextNco,
          usableStandards: usableNow,
        })
        nextColStd = adj.columnStandardId || nextColStd
        nextSuggestSource = adj.suggestionSourceStandardId || nextSuggestSource
        nextNco = adj.ncoMatchesByCol || nextNco
      })

      const restored = getSuggestSnapshot(ids)
      if (restored.targetColumn && columns.some((col) => col.name === restored.targetColumn)) {
        nextSelected = restored.targetColumn
      }

      const skippedSet = new Set(nextSkipped)
      // Carry classification skips into harmonise ruleState so clubs show as Skipped.
      clubHarmoniseEntries(columns).forEach((club) => {
        if (clubSkippedByClassify(club, skippedSet)) nextRule[club.id] = 'skip'
      })

      setClassifiedColumns(columns)
      setColumnCodes(nextCodes)
      setSavedCodes(serverCodes)
      setSelectedCol(nextSelected)
      setNcoMatchesByCol(nextNco)
      setLgdMatchesByCol(nextLgd)
      setHarmRows(nextHarm)
      setHarmDirty(nextHarmDirty)
      setAliasVerified(nextAlias)
      setRuleState(nextRule)
      setOpenRule(nextOpenRule)
      setSkippedColumns(skippedSet)
      setColumnStandardId(nextColStd)
      setSuggestionSourceStandardId(nextSuggestSource)
      Object.entries(nextCodes || {}).forEach(([name, rows]) => {
        const stored = winningSuggestStandard(rows)
        if (isSuggestCatalogueMarker(stored) && !nextSuggestMarker[name]) {
          nextSuggestMarker[name] = stored
        }
      })
      setColumnSuggestMarker(nextSuggestMarker)
      setClassifyHydrated(true)
    }

    const start = ids.length ? loadFromGroups() : loadRecent()

    start
      .then(apply)
      .catch((e) => {
        if (!cancelled) {
          setLoadError(e.message)
          setClassifyHydrated(false)
        }
      })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [metadataIds])

  // Keep a ref payload for pagehide flush without stale closures.
  useEffect(() => {
    const ids = Array.isArray(metadataIds) ? metadataIds.filter(Boolean) : [metadataIds].filter(Boolean)
    draftFlushRef.current = {
      metadataIds: ids,
      selectedCol,
      columnCodes,
      ncoMatchesByCol,
      lgdMatchesByCol,
      harmRows,
      harmDirty,
      aliasVerified,
      ruleState,
      openRule,
      skippedColumns: [...skippedColumns],
      columnStandardId,
      suggestionSourceStandardId,
      columnSuggestMarker,
    }
  }, [
    metadataIds, selectedCol, columnCodes, ncoMatchesByCol, lgdMatchesByCol,
    harmRows, harmDirty, aliasVerified, ruleState, openRule, skippedColumns,
    columnStandardId, suggestionSourceStandardId, columnSuggestMarker,
  ])

  const flushClassifyDraft = () => {
    if (!classifyHydrated) return
    const payload = draftFlushRef.current
    if (!payload?.metadataIds?.length) return
    saveClassifyDraft(payload)
  }

  // Debounced persist — gated until server apply + draft overlay complete.
  useEffect(() => {
    if (!classifyHydrated || loading) return undefined
    const t = setTimeout(() => flushClassifyDraft(), 350)
    return () => clearTimeout(t)
  }, [
    classifyHydrated, loading, metadataIds, selectedCol, columnCodes,
    ncoMatchesByCol, lgdMatchesByCol, harmRows, harmDirty, aliasVerified, ruleState, openRule,
    skippedColumns, columnStandardId, suggestionSourceStandardId, columnSuggestMarker,
  ])

  useEffect(() => {
    if (!classifyHydrated) return undefined
    const onPageHide = () => flushClassifyDraft()
    const onVis = () => {
      if (document.visibilityState === 'hidden') flushClassifyDraft()
    }
    window.addEventListener('pagehide', onPageHide)
    document.addEventListener('visibilitychange', onVis)
    return () => {
      window.removeEventListener('pagehide', onPageHide)
      document.removeEventListener('visibilitychange', onVis)
    }
  }, [classifyHydrated])

  const activeColumn = classifiedColumns.find((c) => c.name === selectedCol)
  const activeCodes = columnCodes[selectedCol] || []
  const ncoMatches = (selectedCol && ncoMatchesByCol[selectedCol]) || null
  const lgdMatches = (selectedCol && lgdMatchesByCol[selectedCol]) || null
  const columnDirty = JSON.stringify(columnCodes[selectedCol]) !== JSON.stringify(savedCodes[selectedCol])

  useEffect(() => {
    const ids = metadataIdList()
    const hasMatches = Boolean(selectedCol && ncoMatchesByCol[selectedCol])
    const snap = getSuggestSnapshot(ids)
    const loadingHere = Boolean(selectedCol && snap.columns?.[selectedCol]?.loading)
    const open = Boolean(selectedCol && (hasMatches || loadingHere || (snap.modalOpen && snap.targetColumn === selectedCol)))
    setNcoPanelOpen(open)
    setSuggestModal(ids, { open, targetColumn: selectedCol || '' })
    setNcoError('')
    setLgdPanelOpen(Boolean(selectedCol && lgdMatchesByCol[selectedCol]))
    setLgdError('')
    // eslint-disable-next-line react-hooks/exhaustive-deps -- selected column drives modal open
  }, [selectedCol])

  useEffect(() => {
    const ids = metadataIdList()
    setLiveSuggestScope(ids)
    const sync = () => {
      const snap = getSuggestSnapshot(ids)
      const colName = selectedCol
      const state = colName ? snap.columns?.[colName] : null
      if (suggestStartRef.current && colName) {
        setNcoLoading(true)
        setNcoPanelOpen(true)
        setNcoMatchesByCol((prev) => syncColumnMatches(prev, colName, { loading: true, matches: null }))
      } else if (state) {
        setNcoLoading(Boolean(state.loading))
        setNcoError(state.error || '')
        setNcoRetrievalMode(state.retrievalMode || '')
        setNcoStage(state.stage || '')
        setNcoProgress(state.progress || null)
        setNcoWaitingMessage(state.waitingMessage || '')
        setNcoJobId(state.jobId || '')
        setNcoAttachToken(state.attachToken || '')
        setNcoMatchesByCol((prev) => syncColumnMatches(prev, colName, state))
        if (state.matches) {
          const appliedKey = `${colName}:${state.generation}`
          if (!state.loading && appliedSuggestRef.current[appliedKey] !== true) {
            appliedSuggestRef.current[appliedKey] = true
            applyNcoMatches(colName, {
              matches: state.matches,
              retrieval_mode: state.retrievalMode,
            }, state.generation)
          }
        }
      }
      if (snap.modalOpen && snap.targetColumn && snap.targetColumn === colName) {
        setNcoPanelOpen(true)
      }
    }
    sync()
    return subscribeSuggestSession(sync)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- store subscription for the live dataset
  }, [metadataIds, selectedCol])

  const setCodeFieldFor = (name, rowIndex, field, value) => {
    setColumnCodes((prev) => ({
      ...prev,
      [name]: (prev[name] || []).map((row, i) => (i === rowIndex ? { ...row, [field]: value } : row)),
    }))
  }
  const setCodeField = (rowIndex, field, value) => setCodeFieldFor(selectedCol, rowIndex, field, value)

  const persistTargets = (targets, rows, { markSavedName } = {}) => {
    if (!targets?.length) return
    const marker = resolveSuggestStandardForSave({
      rows,
      savedRows: markSavedName ? (savedCodes[markSavedName] || []) : [],
      lastSuggestMarker: markSavedName ? columnSuggestMarker[markSavedName] : '',
    })
    const defaultCodes = stampSuggestStandard(rows, marker)
    // One PATCH per (group, names…) with optional per-target codes (title-place fan-out).
    const jobs = []
    const byKey = new Map()
    targets.forEach((t) => {
      if (!t._metadataId || !t.name) return
      if (String(t._metadataId).startsWith('pending-')) return
      const codes = Array.isArray(t.codes)
        ? stampSuggestStandard(t.codes, marker)
        : defaultCodes
      if (!codes.length) return
      const key = `${t._metadataId}::${JSON.stringify(codes)}`
      if (!byKey.has(key)) {
        byKey.set(key, { ownerId: t._metadataId, names: [], codes })
      }
      const bucket = byKey.get(key)
      if (!bucket.names.includes(t.name)) bucket.names.push(t.name)
    })
    byKey.forEach((job) => jobs.push(job))
    if (!jobs.length) {
      if (markSavedName && defaultCodes.length) {
        setSavedCodes((prev) => ({ ...prev, [markSavedName]: defaultCodes }))
      }
      return
    }
    setSaving(true)
    Promise.all(jobs.map(({ ownerId, names, codes }) =>
      fetch(`/api/catalogue/metadata-groups/${ownerId}/classifications`, withAuthHeaders({
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          column_name: names[0],
          column_names: names,
          codes,
          expand_aliases: false,
        }),
      })).then(async (res) => {
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Could not save' }))
          throw new Error(typeof err.detail === 'string' ? err.detail : 'Could not save')
        }
      })
    ))
      .then(() => {
        if (markSavedName && defaultCodes.length) {
          setSavedCodes((prev) => ({ ...prev, [markSavedName]: defaultCodes }))
          // Align draft for saved column(s); keep other columns' unsaved draft values.
          setColumnCodes((prev) => {
            const next = { ...prev, [markSavedName]: defaultCodes }
            draftFlushRef.current = {
              ...draftFlushRef.current,
              columnCodes: next,
            }
            if (classifyHydrated) {
              saveClassifyDraft({
                ...draftFlushRef.current,
                columnCodes: next,
              })
            }
            return next
          })
        }
      })
      .catch(() => {
        // Failed save: leave draft unchanged.
      })
      .finally(() => setSaving(false))
  }

  const columnPersistTargets = (column) => {
    if (!column) return []
    const seen = new Set()
    const out = []
    const add = (name, mid) => {
      const n = String(name || '').trim()
      const id = mid
      if (!n || !id || String(id).startsWith('pending-')) return
      const key = `${id}::${n}`
      if (seen.has(key)) return
      seen.add(key)
      out.push({ name: n, _metadataId: id })
    }
    add(column.name, column._metadataId)
    for (const a of column.aliases || []) {
      add(a.name || column.name, a._metadataId)
    }
    if (!out.length) {
      add(column.name, column.aliases?.[0]?._metadataId)
    }
    return out
  }

  const persistColumnCodes = (column, rows) => {
    if (!column || !rows) return
    const targets = column.name === TITLE_PLACES_COLUMN
      ? titlePlacePersistTargets(rows)
      : columnPersistTargets(column)
    if (!targets.length) return
    persistTargets(targets, rows, { markSavedName: column.name })
  }

  const titlePlacePersistTargets = (filledRows) => {
    const filled = (filledRows || []).map((row) => ({ ...row }))
    const groupMap = titlePlacesByGroup && typeof titlePlacesByGroup === 'object'
      ? titlePlacesByGroup
      : {}
    const ids = Object.keys(groupMap).length
      ? Object.keys(groupMap)
      : (Array.isArray(metadataIds) ? metadataIds : (metadataIds ? [metadataIds] : []))
        .filter((id) => id && !String(id).startsWith('pending-'))
    const targets = []
    for (const id of ids) {
      const places = groupMap[id]
      let codes = filled
      if (Array.isArray(places) && places.length) {
        const want = new Set(places.map((p) => String(p || '').trim().toLowerCase()).filter(Boolean))
        codes = filled.filter((r) => want.has(String(r?.value || '').trim().toLowerCase()))
      }
      if (!codes.length) continue
      targets.push({ name: TITLE_PLACES_COLUMN, _metadataId: id, codes })
    }
    // Fallback: single known group with full list (legacy / no per-group map).
    if (!targets.length) {
      const mid = titlePlacesMetaId
        || classifiedColumns.find((c) => c._metadataId)?._metadataId
        || (Array.isArray(metadataIds) ? metadataIds[0] : metadataIds)
      if (mid && !String(mid).startsWith('pending-') && filled.length) {
        targets.push({ name: TITLE_PLACES_COLUMN, _metadataId: mid, codes: filled })
      }
    }
    return targets
  }

  const persistHarmoniseEntry = (entry, rows, { learnAliases = false } = {}) => {
    const targets = entry.isClub
      ? (entry.members || []).map((m) => ({
          name: m.name,
          _metadataId: m.metadataId || m.column?._metadataId,
        }))
      : [{ name: entry.name, _metadataId: entry.metadataId || entry.column?._metadataId }]
    persistTargets(
      targets,
      rows,
      { markSavedName: entry.sourceName },
    )
    // Learn aliases only from explicit Verify — never from ordinary Save / auto-fill.
    if (
      learnAliases
      && (isOccupationColumn(entry.sourceName) || isOccupationColumn(entry.name))
    ) {
      const matches = ncoMatchesByCol[entry.sourceName] || {}
      const aliases = (rows || []).map((row) => {
        const m = matches[row.value]
        const code = String(row.code || '').trim()
        // Prefer the level of the candidate that matches the saved code.
        // Never default to ``division`` — that poisoned alias memory with
        // family/group/occupation codes stored under the wrong level.
        const pool = []
        if (m?.code) pool.push(m)
        for (const c of (m?.candidates || [])) pool.push(c)
        for (const c of (m?.alternatives || [])) pool.push(c)
        const hit = pool.find((c) => String(c?.code || '').trim() === code && c?.level)
        const level = hit?.level || (m?.code && String(m.code).trim() === code ? m.level : null)
        return {
          value: row.value,
          code,
          title: String(row.definition || hit?.title || m?.title || '').trim() || null,
          level,
          ambiguous: Boolean(m?.ambiguous),
        }
      }).filter((a) => {
        if (!a.value || !a.code || !a.level) return false
        if (a.ambiguous) return false
        // Only persist real NCO digit codes — never identity label→label maps.
        if (!/^\d{1,4}(?:\.\d+)*$/.test(a.code)) return false
        if (a.code.toLowerCase() === String(a.value).trim().toLowerCase()) return false
        return true
      })
      if (aliases.length) {
        fetch('/api/catalogue/nco-aliases', withAuthHeaders({
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ aliases }),
        }))
          .then(async (res) => {
            const data = await res.json().catch(() => ({}))
            if (Array.isArray(data.conflicts) && data.conflicts.length) {
              console.warn('NCO alias conflicts (existing mappings kept):', data.conflicts)
            }
          })
          .catch(() => {})
      }
    }
  }

  const setHarmField = (entry, rowIndex, field, value) => {
    setHarmDirty((prev) => ({ ...prev, [entry.id]: true }))
    setHarmRows((prev) => ({
      ...prev,
      [entry.id]: (prev[entry.id] || columnCodes[entry.sourceName] || []).map((row, i) => (
        i === rowIndex ? { ...row, [field]: value } : row
      )),
    }))
    setCodeFieldFor(entry.sourceName, rowIndex, field, value)
  }

  useEffect(() => {
    setHarmRows((prev) => {
      const next = { ...prev }
      clubHarmoniseEntries(classifiedColumns).forEach((club) => {
        if (harmDirty[club.id] || aliasVerified[club.id]) return
        const source = columnCodes[club.sourceName]
        if (source) next[club.id] = cloneCodeRows(source)
      })
      return next
    })
  }, [columnCodes, classifiedColumns, harmDirty, aliasVerified])

  const saveColumnCodes = () => {
    // Ordinary Save must not learn aliases (auto-fill / LLM rows would poison memory).
    persistColumnCodes(activeColumn, columnCodes[selectedCol])
    const ids = metadataIdList()
    const snap = getSuggestSnapshot(ids)
    const picks = { ...(snap.columns?.[selectedCol]?.picks || {}) }
    const rows = columnCodes[selectedCol] || []
    Object.keys(picks).forEach((value) => {
      const row = rows.find((item) => String(item?.value || '') === String(value))
      const saved = String(row?.code || '').trim()
      const pickCode = String(picks[value]?.code || '').trim()
      if (saved && saved !== '-' && pickCode && saved !== pickCode) delete picks[value]
    })
    setSuggestPicks(ids, selectedCol, picks)
  }

  const applyAiDefinitions = (byCol, columnNames, { clearNcoGate = false, overwrite = false } = {}) => {
    // Default: only fill blank definitions so steward/manual text is preserved.
    // Pass overwrite=true only for an explicit "refill all" request.
    let applied = 0
    for (const name of columnNames) {
      const defs = byCol[name] || {}
      for (const row of (columnCodes[name] || [])) {
        const value = String(row.value ?? '')
        const existing = String(row.definition ?? '').trim()
        if (existing && !overwrite) continue
        const raw = defs[row.value]
          || (row.code ? defs[row.code] : undefined)
          || Object.entries(defs).find(([k]) => k.trim().toLowerCase() === value.trim().toLowerCase())?.[1]
        if (typeof raw === 'string' && raw.trim()) applied += 1
        else if (raw && typeof raw === 'object' && String(raw.definition || '').trim()) applied += 1
      }
    }
    setColumnCodes((prev) => {
      const next = { ...prev }
      for (const name of columnNames) {
        const defs = byCol[name] || {}
        next[name] = (prev[name] || []).map((row) => {
          const value = String(row.value ?? '')
          const existing = String(row.definition ?? '').trim()
          if (existing && !overwrite) {
            return row
          }
          const raw = defs[row.value]
            || (row.code ? defs[row.code] : undefined)
            || Object.entries(defs).find(([k]) => k.trim().toLowerCase() === value.trim().toLowerCase())?.[1]
          let definition = row.definition
          if (typeof raw === 'string' && raw.trim()) {
            definition = raw
          } else if (raw && typeof raw === 'object' && String(raw.definition || '').trim()) {
            definition = String(raw.definition)
          }
          // Fill with AI only writes definitions. Code stays manual except when
          // Suggest NCO codes auto-fills a high-confidence NCO digit code.
          return {
            ...row,
            definition: definition ?? '',
          }
        })
      }
      return next
    })
    if (clearNcoGate) {
      setNcoNeedsStandard(false)
      setNcoError('')
    }
    return applied
  }

  const valuesNeedingDefinitions = (colName) => (
    (columnCodes[colName] || [])
      .filter((r) => !String(r.definition || '').trim())
      .map((r) => r.value || r.code)
      .filter(Boolean)
  )

  const summarizeFillErrors = (errors, filledCount) => {
    const list = Array.isArray(errors) ? errors : []
    if (!list.length) return ''
    const sample = list[0]?.error || list[0]?.column || 'unknown'
    if (filledCount > 0) {
      return `Filled ${filledCount} definition${filledCount !== 1 ? 's' : ''}; ${list.length} batch${list.length !== 1 ? 'es' : ''} failed (${sample}).`
    }
    return list.length === 1
      ? `Could not fill definitions (${sample}).`
      : `Could not fill definitions (${list.length} errors). ${sample}`
  }

  const requestFillDefinitions = (columns, { allowOccupation = false } = {}) => (
    fetch('/api/catalogue/fill-definitions', withAuthHeaders(withLlmKeyHeaders({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ columns, allow_occupation: Boolean(allowOccupation) }),
    })))
      .then(async (res) => {
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Could not fill definitions' }))
          throw new Error(typeof err.detail === 'string' ? err.detail : 'Could not fill definitions')
        }
        return res.json()
      })
  )

  const fillDefinitionsWithAi = ({ allowOccupation = false } = {}) => {
    if (!activeColumn) return
    if (skippedColumns.has(activeColumn.name)) return
    if (!allowOccupation && isOccupationColumn(selectedCol)) return
    if (!hasLlmKey) {
      setFillAiError('LLM key not configured — add your API key in Settings to fill definitions with AI.')
      return
    }
    // Retries only request values that still lack a definition.
    const columns = [{
      name: activeColumn.name,
      metadata_id: activeColumn._metadataId || activeColumn.aliases?.[0]?._metadataId || null,
      values: valuesNeedingDefinitions(activeColumn.name),
    }].filter((c) => c.values.length)
    if (!columns.length) {
      setFillAiError('All definitions are already filled for this column.')
      return
    }
    setFillAiLoading(true)
    setFillAiError('')
    requestFillDefinitions(columns, { allowOccupation })
      .then((data) => {
        const applied = applyAiDefinitions(data.definitions || {}, [activeColumn.name], {
          clearNcoGate: allowOccupation,
        })
        const errMsg = summarizeFillErrors(data.errors, applied)
        if (errMsg) setFillAiError(errMsg)
        else if (applied === 0) setFillAiError('AI returned no definitions for the remaining values.')
      })
      .catch((e) => setFillAiError(e.message))
      .finally(() => setFillAiLoading(false))
  }

  const fillAllDefinitionsWithAi = () => {
    if (!hasLlmKey) {
      setFillAiError('LLM key not configured — add your API key in Settings to fill definitions with AI.')
      return
    }
    const columns = classifiedColumns
      .filter((col) => !skippedColumns.has(col.name))
      .map((col) => ({
        name: col.name,
        metadata_id: col._metadataId || col.aliases?.[0]?._metadataId || null,
        values: valuesNeedingDefinitions(col.name),
      }))
      .filter((c) => c.values.length)
    if (!columns.length) {
      setFillAiError('All definitions are already filled.')
      return
    }
    setFillAiLoading(true)
    setFillAllAiLoading(true)
    setFillAiError('')
    requestFillDefinitions(columns, { allowOccupation: true })
      .then((data) => {
        const names = columns.map((c) => c.name)
        const applied = applyAiDefinitions(
          data.definitions || {},
          names,
          { clearNcoGate: true },
        )
        const errMsg = summarizeFillErrors(data.errors, applied)
        if (errMsg) setFillAiError(errMsg)
        else if (applied === 0) setFillAiError('AI returned no definitions for the remaining values.')
      })
      .catch((e) => setFillAiError(e.message))
      .finally(() => {
        setFillAiLoading(false)
        setFillAllAiLoading(false)
      })
  }

  const goClassificationSettings = () => {
    router.push('/settings?tab=classification')
  }

  const columnMapped = (name) => {
    if (skippedColumns.has(name)) return true
    const rows = columnCodes[name] || []
    return rows.length > 0 && rows.every(rowMapped)
  }
  // Clubs skipped on the classification page are omitted from Harmonisation entirely.
  const harmoniseClubs = clubHarmoniseEntries(classifiedColumns).filter(
    (club) => !clubSkippedByClassify(club, skippedColumns),
  )
  const clubReady = (club) => {
    if (ruleState[club.id] === 'skip' || clubSkippedByClassify(club, skippedColumns)) return true
    if (!aliasVerified[club.id]) return false
    const rows = harmRows[club.id] || columnCodes[club.sourceName] || []
    return rows.length > 0 && rows.every(rowMapped)
  }
  const classReady = !loading && !loadError && classifiedColumns.length > 0
    && classifiedColumns.every((c) => columnMapped(c.name))
    && harmoniseClubs.every(clubReady)

  // Classification page is complete when every non-skipped column has code + definition.
  const classificationComplete = !loading && !loadError
    && classifiedColumns.length > 0
    && classifiedColumns.every((c) => columnMapped(c.name))

  // Unlock Harmonisation navigation once columns are loaded (incomplete codes warn first).
  const canOpenHarmonisation = !loading && !loadError && classifiedColumns.length > 0
  const noClassificationColumns = !loading && !loadError && classifiedColumns.length === 0

  useEffect(() => {
    onClassificationCompleteChange?.(canOpenHarmonisation)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canOpenHarmonisation])

  const buildIncompleteSummary = () => {
    let unfilledRows = 0
    let incompleteColumns = 0
    const columnDetails = []
    for (const col of classifiedColumns) {
      if (skippedColumns.has(col.name)) continue
      const rows = columnCodes[col.name] || []
      const gaps = []
      rows.forEach((row, index) => {
        const missingCode = !String(row?.code || '').trim()
        const missingDefinition = !String(row?.definition || '').trim()
        if (!missingCode && !missingDefinition) return
        const fields = []
        if (missingCode) fields.push('code')
        if (missingDefinition) fields.push('definition')
        gaps.push({
          index,
          value: String(row?.value || '').trim() || `Row ${index + 1}`,
          fields,
        })
      })
      if (gaps.length > 0 || rows.length === 0) {
        incompleteColumns += 1
        unfilledRows += gaps.length || (rows.length === 0 ? 1 : 0)
        columnDetails.push({
          name: col.name,
          emptyList: rows.length === 0,
          gaps,
        })
      }
    }
    const pendingHarmonise = harmoniseClubs.filter((club) => !clubReady(club)).length
    return {
      unfilledRows,
      incompleteColumns,
      pendingHarmonise,
      columnDetails,
      noColumns: !loading && !loadError && classifiedColumns.length === 0,
    }
  }

  // Always track incomplete columns for the locator strip; field highlight in
  // the editor still waits until the user dismisses the incomplete dialog.
  const incompleteColumnNames = useMemo(() => new Set(
    classifiedColumns
      .filter((c) => {
        if (skippedColumns.has(c.name)) return false
        const rows = columnCodes[c.name] || []
        return rows.length === 0 || rows.some((row) => !rowMapped(row))
      })
      .map((c) => c.name),
  ), [classifiedColumns, columnCodes, skippedColumns])

  /** Drop skipped dimensions from stored classifications so catalogue download
   * does not append empty Code/Definition columns for them. */
  const stripClassificationColumns = (columnNames) => {
    const names = [...new Set((columnNames || []).map((n) => String(n || '').trim()).filter(Boolean))]
    if (!names.length) return Promise.resolve()
    const byMeta = {}
    for (const col of classifiedColumns) {
      if (!names.includes(col.name)) continue
      const mid = col._metadataId || col.aliases?.[0]?._metadataId
      if (!mid || String(mid).startsWith('pending-')) continue
      if (!byMeta[mid]) byMeta[mid] = []
      if (!byMeta[mid].includes(col.name)) byMeta[mid].push(col.name)
      for (const a of col.aliases || []) {
        const an = a.name || a.sourceName
        if (an && !byMeta[mid].includes(an)) byMeta[mid].push(an)
      }
    }
    // Also strip by explicit name when column meta is missing (harmonise-only).
    for (const name of names) {
      for (const col of classifiedColumns) {
        if (col.name !== name) continue
        const mid = col._metadataId || col.aliases?.[0]?._metadataId
        if (!mid || String(mid).startsWith('pending-')) continue
        if (!byMeta[mid]) byMeta[mid] = []
        if (!byMeta[mid].includes(name)) byMeta[mid].push(name)
      }
    }
    const entries = Object.entries(byMeta)
    if (!entries.length) return Promise.resolve()
    return Promise.all(entries.map(([ownerId, cols]) =>
      fetch(`/api/catalogue/metadata-groups/${ownerId}/classifications`, withAuthHeaders({
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          column_name: cols[0],
          column_names: cols,
          remove: true,
        }),
      })).then(async (res) => {
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'Could not remove classification' }))
          throw new Error(typeof err.detail === 'string' ? err.detail : 'Could not remove classification')
        }
      })
    )).catch(() => { /* leave local skip state; download gate still skips empty fills */ })
  }

  const applySkippedColumns = (names) => {
    const nextSet = new Set((names || []).map((n) => String(n || '').trim()).filter(Boolean))
    const clubs = clubHarmoniseEntries(classifiedColumns)
    setSkippedColumns(nextSet)
    setRuleState((prev) => mergeClassifySkipsIntoRuleState(prev, clubs, nextSet, { clearUncovered: true }))
    // Newly skipped names only (avoid re-stripping on every dialog confirm).
    const added = [...nextSet].filter((n) => !skippedColumns.has(n))
    if (added.length) stripClassificationColumns(added)
  }

  const unskipColumn = (name) => {
    if (!name || !skippedColumns.has(name)) return
    const nextSet = new Set(skippedColumns)
    nextSet.delete(name)
    const clubs = clubHarmoniseEntries(classifiedColumns)
    setSkippedColumns(nextSet)
    setRuleState((prev) => {
      const next = { ...prev }
      for (const club of clubs) {
        if (clubSkippedByClassify(club, nextSet)) {
          next[club.id] = 'skip'
          continue
        }
        if (club.sourceName === name || club.name === name) {
          delete next[club.id]
        }
      }
      return next
    })
  }

  useEffect(() => {
    if (highlightIncomplete && incompleteColumnNames.size === 0) {
      setHighlightIncomplete(false)
    }
  }, [highlightIncomplete, incompleteColumnNames])

  const runPublish = async () => {
    if (publishing) return
    setPublishing(true)
    setPublishError('')
    setPublishConfirm(null)
    try {
      const toStrip = new Set(skippedColumns)
      for (const club of harmoniseClubs) {
        if (ruleState[club.id] !== 'skip' && !clubSkippedByClassify(club, skippedColumns)) continue
        if (club.sourceName) toStrip.add(club.sourceName)
        if (club.name) toStrip.add(club.name)
        for (const m of club.members || []) {
          if (m.name) toStrip.add(m.name)
          if (m.sourceName) toStrip.add(m.sourceName)
        }
      }
      await stripClassificationColumns([...toStrip])
      await Promise.resolve(onContinue?.())
      clearClassifyDraft()
    } catch (e) {
      setPublishError(e.message || 'Could not continue to publish')
    } finally {
      setPublishing(false)
    }
  }

  const publishRelease = () => {
    if (publishing) return
    setPublishError('')
    const summary = buildIncompleteSummary()
    const issues = []
    if (summary.noColumns) {
      issues.push('No classification columns were found for this dataset.')
    }
    if (summary.unfilledRows > 0) {
      issues.push(
        `${summary.unfilledRows} code/definition row${summary.unfilledRows === 1 ? '' : 's'} ` +
        `${summary.unfilledRows === 1 ? 'is' : 'are'} still empty across ` +
        `${summary.incompleteColumns} column${summary.incompleteColumns === 1 ? '' : 's'}.`,
      )
    }
    if (summary.pendingHarmonise > 0) {
      issues.push(
        `${summary.pendingHarmonise} harmonisation club${summary.pendingHarmonise === 1 ? '' : 's'} ` +
        `${summary.pendingHarmonise === 1 ? 'has' : 'have'} not been verified or skipped.`,
      )
    }
    if (issues.length === 0 || (issues.length === 1 && summary.noColumns)) {
      runPublish()
      return
    }
    setPublishConfirm({
      title: 'Classification is incomplete',
      body: (
        <div className="flex flex-col gap-2">
          <p className="m-0">You can still publish, but the following is unfinished:</p>
          <ul className="m-0 list-disc space-y-1 pl-5">
            {issues.map((line) => <li key={line}>{line}</li>)}
          </ul>
        </div>
      ),
    })
  }

  const pollNcoJob = (occName, jobId, attachToken) => {
    clearNcoPoll()
    const tick = () => {
      fetch(`/api/catalogue/match-nco/${encodeURIComponent(jobId)}`, withAuthHeaders())
        .then(async (res) => {
          if (res.status === 404) {
            try { sessionStorage.removeItem(ncoSessionKey(occName)) } catch { /* ignore */ }
            setNcoJobId('')
            setNcoAttachToken('')
            setNcoLoading(false)
            setNcoStage('')
            setNcoError('')
            return null
          }
          if (!res.ok) {
            const err = await res.json().catch(() => ({}))
            const stdName = classificationStandardName || 'classification'
            throw new Error(
              formatApiErrorDetail(err.detail, classificationMatchFallback(stdName)),
            )
          }
          return res.json()
        })
        .then((data) => {
          if (!data) return
          setNcoStage(data.stage || data.status || '')
          setNcoProgress(data.progress || null)
          setNcoWaitingMessage(data.worker_message || '')
          const status = String(data.status || '')
          const claimedAt = data.claimed_at
          const maxWait = Number(data.max_wait_sec) || ncoBudgetRef.current.maxWaitSec || 600
          ncoBudgetRef.current.maxWaitSec = maxWait
          if (claimedAt && !ncoBudgetRef.current.claimed) {
            ncoBudgetRef.current.claimed = true
            ncoBudgetRef.current.startedAt = Date.now()
          }
          if (ncoBudgetRef.current.claimed) {
            const elapsed = (Date.now() - ncoBudgetRef.current.startedAt) / 1000
            if (elapsed > maxWait && status !== 'done' && status !== 'error') {
              setNcoError(
                `Timed out waiting for ${classificationStandardName || 'classification'} match. You can Suggest again — a finished job may still be cached briefly.`,
              )
              setNcoLoading(false)
              clearNcoPoll()
              return
            }
          }
          if (status === 'done') {
            applyNcoMatches(occName, data)
            try { sessionStorage.removeItem(ncoSessionKey(occName)) } catch { /* ignore */ }
            setNcoJobId('')
            setNcoAttachToken('')
            setNcoLoading(false)
            setNcoStage('')
            clearNcoPoll()
            return
          }
          if (status === 'error' || status === 'cancelled') {
            const stdName = classificationStandardName || 'classification'
            setNcoError(
              formatApiErrorDetail(data.error, classificationMatchFallback(stdName)),
            )
            try { sessionStorage.removeItem(ncoSessionKey(occName)) } catch { /* ignore */ }
            setNcoJobId('')
            setNcoAttachToken('')
            setNcoLoading(false)
            clearNcoPoll()
            return
          }
          ncoPollRef.current = setTimeout(tick, 1500)
        })
        .catch((e) => {
          setNcoError(e.message)
          setNcoLoading(false)
          clearNcoPoll()
        })
    }
    tick()
  }

  const suggestNcoCodes = () => {
    if (selectedCol && skippedColumns.has(selectedCol)) return
    const activeColMeta = columnByName(selectedCol)
    if (selectedCol && !columnOffersClassificationSuggest(selectedCol, activeColMeta)) return
    setNcoPanelOpen(true)
    suggestStartRef.current = true
    setNcoLoading(true)
    setNcoStage('queued')
    setNcoProgress(null)
    setNcoWaitingMessage('')
    setNcoError('')
    if (selectedCol) {
      setNcoMatchesByCol((prev) => syncColumnMatches(prev, selectedCol, { loading: true, matches: null }))
    }
    // Local retrieval does not require an LLM key (DHARA_NCO_LLM defaults off).
    // Fill with AI still requires a key elsewhere.

    const runMatch = () => {
      setNcoNeedsStandard(false)
      const values = activeCodes.map((r) => r.value || r.code).filter(Boolean)
      const occName = selectedCol
      clearNcoPoll()
      setNcoLoading(true)
      setNcoError('')
      setNcoRetrievalMode('')
      setNcoStage('queued')
      setNcoProgress(null)
      setNcoWaitingMessage('')
      ncoBudgetRef.current = { startedAt: Date.now(), maxWaitSec: 600, claimed: false }
      const chosenStandardId = standardIdForColumn(occName)
      if (chosenStandardId == null) {
        restoreStartingMatches(occName)
        setNcoError('Pick a classification catalogue for this column before Suggest.')
        setNcoLoading(false)
        return
      }
      const chosenName = standardNameForId(chosenStandardId) || classificationStandardName
      setClassificationStandardName(chosenName)
      setSuggestionSourceStandardId((prev) => ({
        ...prev,
        [occName]: Number(chosenStandardId),
      }))
      const ids = metadataIdList()
      const chosenStandard = (classificationStandards || []).find(
        (item) => Number(item.id) === Number(chosenStandardId),
      ) || { id: chosenStandardId, name: chosenName }
      const capture = beginSuggest({
        metadataIds: ids,
        column: occName,
        standard: chosenStandard,
        suggestionSourceId: chosenStandardId,
      })
      suggestStartRef.current = false
      startDockerSuggest(capture, {
        url: '/api/catalogue/match-nco',
        init: withAuthHeaders(withLlmKeyHeaders({
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            values,
            standard_id: chosenStandardId,
          }),
        })),
        standardName: chosenName,
        errorMessage: (err) => formatApiErrorDetail(
          err.detail,
          classificationMatchFallback(chosenName || 'classification'),
        ),
      }, {
        fetchImpl: fetch,
        authInit: withAuthHeaders(),
      }).then((result) => {
        if (!result?.done || !result.data) return
        const current = getSuggestSnapshot(ids).columns?.[occName]
        if (!suggestCaptureIsCurrent(capture, current)) return
        applyNcoMatches(occName, result.data, capture.generation)
      })
    }

    // Re-check so a standard uploaded in Settings is picked up without remount.
    setNcoLoading(true)
    setNcoError('')
    fetch('/api/catalogue/classification-standards', withAuthHeaders())
      .then(async (res) => {
        const data = await res.json().catch(() => ({}))
        if (!res.ok) throw new Error(data.detail || 'Failed to load standards')
        return Array.isArray(data.standards) ? data.standards : []
      })
      .then((standards) => {
        setClassificationStandards(standards)
        const usable = standards.filter((s) => !s.activation_blocked)
        const ready = usable.length > 0
        setNcoStandardReady(ready)
        const selected = standards.find((s) => s.is_selected) || usable[0]
        if (selected?.name) setClassificationStandardName(selected.name)
        if (!ready) {
          restoreStartingMatches(selectedCol)
          setNcoLoading(false)
          setNcoNeedsStandard(true)
          setNcoError('No classification standard available. Check Settings, or fill definitions with AI instead.')
          return
        }
        runMatch()
      })
      .catch(() => {
        if (ncoStandardReady) {
          runMatch()
          return
        }
        restoreStartingMatches(selectedCol)
        setNcoLoading(false)
        setNcoNeedsStandard(true)
        setNcoError('No classification standard available. Check Settings, or fill definitions with AI instead.')
      })
  }

  // When probe metadata + Settings standards are both ready, auto-select singles
  // and clear stale suggestion picks without wiping confirmed codes.
  useEffect(() => {
    if (!classifyHydrated || !usableStandards.length || !classifiedColumns.length) return
    let nextColStd = { ...columnStandardId }
    let nextSource = { ...suggestionSourceStandardId }
    let nextMatches = { ...ncoMatchesByCol }
    classifiedColumns.forEach((col) => {
      const adj = applyStaleSuggestSelection({
        column: col,
        columnStandardId: nextColStd,
        suggestionSourceStandardId: nextSource,
        ncoMatchesByCol: nextMatches,
        usableStandards,
      })
      nextColStd = adj.columnStandardId || nextColStd
      nextSource = adj.suggestionSourceStandardId || nextSource
      nextMatches = adj.ncoMatchesByCol || nextMatches
    })
    const sameStd = JSON.stringify(nextColStd) === JSON.stringify(columnStandardId)
    const sameSrc = JSON.stringify(nextSource) === JSON.stringify(suggestionSourceStandardId)
    const sameMatch = JSON.stringify(Object.keys(nextMatches).sort())
      === JSON.stringify(Object.keys(ncoMatchesByCol).sort())
    if (!sameStd) setColumnStandardId(nextColStd)
    if (!sameSrc) setSuggestionSourceStandardId(nextSource)
    const ids = Array.isArray(metadataIds) ? metadataIds.filter(Boolean) : [metadataIds].filter(Boolean)
    dropStaleCatalogueMatches(ids, classificationStandards || [], nextColStd)
    const snap = getSuggestSnapshot(ids)
    Object.keys(nextMatches).forEach((col) => {
      if (snap.columns?.[col] && snap.columns[col].matches == null) delete nextMatches[col]
    })
    const sameMatchAfter = JSON.stringify(Object.keys(nextMatches).sort())
      === JSON.stringify(Object.keys(ncoMatchesByCol).sort())
    if (!sameMatchAfter) setNcoMatchesByCol(nextMatches)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional: run on probe/standards readiness
  }, [classifyHydrated, usableStandards, classifiedColumns])

  // Resume store-owned desktop jobs on remount. Never DELETE and never start a second poller.
  useEffect(() => {
    if (!classifyHydrated) return undefined
    const ids = metadataIdList()
    resumeDesktopJobs(ids, {
      fetchImpl: fetch,
      authInit: withAuthHeaders(),
      standardName: classificationStandardName,
      errorMessage: (err) => formatApiErrorDetail(
        err.detail,
        classificationMatchFallback(classificationStandardName || 'classification'),
      ),
    })
    return undefined
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [classifyHydrated, metadataIds])

  const pickLgdCandidate = (value, candidate) => {
    const targetCol = selectedCol
    if (!targetCol || !candidate) return
    const code = String(candidate.code || candidate.lgd_code || '').trim()
    if (!code) return
    const title = candidate.title != null && candidate.title !== ''
      ? String(candidate.title)
      : (candidate.name_english != null && candidate.name_english !== ''
        ? String(candidate.name_english)
        : '')
    const currentRow = (columnCodes[targetCol] || []).find((row) => (
      String(row?.value || row?.code || '').trim() === String(value || '').trim()
    ))
    const alreadyPicked = String(currentRow?.code || '').trim() === code
    rememberSuggestMarker(targetCol, 'lgd')
    setColumnCodes((prev) => {
      const rows = prev[targetCol] || []
      return {
        ...prev,
        [targetCol]: rows.map((row) => {
          const rowKey = String(row?.value || row?.code || '').trim()
          if (rowKey !== String(value || '').trim()) return row
          if (alreadyPicked) {
            return { ...row, code: '', definition: '' }
          }
          return { ...row, code, definition: title || row.definition, suggest_standard: 'lgd' }
        }),
      }
    })
    setLgdMatchesByCol((prev) => {
      const colMatches = { ...(prev[targetCol] || {}) }
      const existing = colMatches[value]
      if (!existing) return prev
      if (alreadyPicked) {
        colMatches[value] = {
          ...existing,
          code: null,
          lgd_code: null,
          chosen: false,
          ambiguous: true,
          auto_fill: false,
          needs_manual_review: true,
          confidence: existing.confidence === 'high' ? 'medium' : existing.confidence,
        }
        return { ...prev, [targetCol]: colMatches }
      }
      colMatches[value] = {
        ...existing,
        code,
        lgd_code: code,
        title: title || existing.title,
        name_english: title || existing.name_english,
        entity_type: candidate.entity_type || existing.entity_type,
        level: candidate.entity_type || existing.level,
        hierarchy: candidate.hierarchy ?? existing.hierarchy,
        hierarchy_parts: candidate.hierarchy_parts ?? existing.hierarchy_parts,
        ambiguous: false,
        auto_fill: false,
        needs_manual_review: false,
        confidence: 'high',
        chosen: true,
      }
      return { ...prev, [targetCol]: colMatches }
    })
  }

  const clearNcoPick = (value) => {
    const targetCol = selectedCol
    if (!targetCol || value == null || value === '') return
    setColumnCodes((prev) => {
      const rows = prev[targetCol] || []
      let changed = false
      const nextRows = rows.map((row) => {
        if (row.value !== value) return row
        if (!String(row.code || '').trim() || String(row.code).trim() === '-') return row
        changed = true
        return { ...row, code: '', definition: '' }
      })
      if (!changed) return prev
      return { ...prev, [targetCol]: nextRows }
    })
    setNcoMatchesByCol((prev) => {
      const colMatches = { ...(prev[targetCol] || {}) }
      const existing = colMatches[value]
      if (!existing) return prev
      colMatches[value] = {
        ...existing,
        chosen: false,
        status: existing.status === 'steward_pick' ? 'needs_review' : existing.status,
        auto_fill: false,
        needs_manual_review: true,
        ambiguous: Boolean(
          (existing.candidates && existing.candidates.length > 1)
          || (existing.alternatives && existing.alternatives.length > 0),
        ),
      }
      return { ...prev, [targetCol]: colMatches }
    })
  }

  const confirmNcoPicks = (picks) => {
    const targetCol = selectedCol
    if (!targetCol || !picks || typeof picks !== 'object') return
    const entries = Object.entries(picks).filter(([, candidate]) => candidate)
    if (!entries.length) return

    const applied = new Map()
    for (const [value, candidate] of entries) {
      const code = String(candidate.code || '').trim()
      if (!code || !isStandardCode(code)) continue
      const title = candidate.title != null && candidate.title !== ''
        ? String(candidate.title)
        : ''
      const level = candidate.level || null
      if (!level) continue
      applied.set(value, {
        code,
        title,
        level,
        division_code: candidate.division_code ?? null,
        division_title: candidate.division_title ?? null,
        subdivision_code: candidate.subdivision_code ?? null,
        subdivision_title: candidate.subdivision_title ?? null,
        group_code: candidate.group_code ?? null,
        group_title: candidate.group_title ?? null,
        family_code: candidate.family_code ?? null,
        family_title: candidate.family_title ?? null,
      })
    }
    if (!applied.size) return
    rememberSuggestMarker(
      targetCol,
      standardKeyForId(
        suggestionSourceStandardId[targetCol] ?? standardIdForColumn(targetCol),
      ) || winningSuggestStandard(columnCodes[targetCol]),
    )

    setColumnCodes((prev) => {
      const rows = prev[targetCol] || []
      return {
        ...prev,
        [targetCol]: stampSuggestStandard(rows.map((row) => {
          const pick = applied.get(row.value)
          if (!pick) return row
          return {
            ...row,
            code: pick.code,
            definition: pick.title || row.definition,
          }
        }), standardKeyForId(
          suggestionSourceStandardId[targetCol] ?? standardIdForColumn(targetCol),
        ) || (isSuggestCatalogueMarker(winningSuggestStandard(rows))
          ? winningSuggestStandard(rows)
          : '')),
      }
    })
    setNcoMatchesByCol((prev) => {
      const colMatches = { ...(prev[targetCol] || {}) }
      let changed = false
      for (const [value, pick] of applied) {
        const existing = colMatches[value]
        if (!existing) continue
        changed = true
        colMatches[value] = {
          ...existing,
          code: pick.code,
          title: pick.title || existing.title,
          level: pick.level,
          division_code: pick.division_code ?? existing.division_code,
          division_title: pick.division_title ?? existing.division_title,
          subdivision_code: pick.subdivision_code ?? existing.subdivision_code,
          subdivision_title: pick.subdivision_title ?? existing.subdivision_title,
          group_code: pick.group_code ?? existing.group_code,
          group_title: pick.group_title ?? existing.group_title,
          family_code: pick.family_code ?? existing.family_code,
          family_title: pick.family_title ?? existing.family_title,
          ambiguous: false,
          auto_fill: false,
          needs_manual_review: false,
          confidence: 'high',
          status: 'steward_pick',
          chosen: true,
        }
      }
      if (!changed) return prev
      return { ...prev, [targetCol]: colMatches }
    })
    setNcoPanelOpen(false)
    const ids = metadataIdList()
    setSuggestModal(ids, { open: false, targetColumn: targetCol })
    clearSuggestPicks(ids, targetCol)
  }

  const closeNcoPreview = () => {
    setNcoPanelOpen(false)
    setSuggestModal(metadataIdList(), { open: false, targetColumn: selectedCol || '' })
  }

  const mapLgdMatchRows = (rows, matches) => (
    (rows || []).map((row) => {
      const key = String(row?.value || row?.code || '').trim()
      const m = matches[key] || matches[row.value]
      if (!m) {
        return { ...row, code: '-', definition: '-' }
      }
      if (!m.auto_fill) return row
      const code = String(m.code || m.lgd_code || '').trim()
      if (!code || !/^\d+$/.test(code)) {
        return { ...row, code: '-', definition: '-' }
      }
      return {
        ...row,
        code,
        definition: m.title != null && m.title !== ''
          ? String(m.title)
          : (m.name_english != null && m.name_english !== '' ? String(m.name_english) : row.definition),
        suggest_standard: 'lgd',
      }
    })
  )

  const applyLgdMatchRows = (targetCol, rows, matches) => {
    setLgdMatchesByCol((prev) => ({ ...prev, [targetCol]: matches }))
    const nextRows = stampSuggestStandard(mapLgdMatchRows(rows, matches), 'lgd')
    rememberSuggestMarker(targetCol, 'lgd')
    setColumnCodes((prev) => {
      const current = prev[targetCol] || rows
      return { ...prev, [targetCol]: stampSuggestStandard(mapLgdMatchRows(current, matches), 'lgd') }
    })
    return nextRows
  }

  const rememberLgdScope = (targetCol, data) => {
    if (data?.scope) setLgdScopeResultByCol((prev) => ({ ...prev, [targetCol]: data.scope }))
    if (Array.isArray(data?.available_states)) setLgdAvailableStates(data.available_states)
  }

  const suggestLgdCodes = (scopeOverride) => {
    const targetCol = selectedCol
    if (targetCol && skippedColumns.has(targetCol)) return
    const rows = (targetCol && columnCodes[targetCol]) || []
    const colMeta = classifiedColumns.find((c) => c.name === targetCol)
    if (!targetCol || !columnOffersLgdSuggest(colMeta)) return
    const values = rows.map((r) => r.value || r.code).filter(Boolean)
    if (!values.length) return
    const metaId = colMeta?._metadataId
      || colMeta?.aliases?.[0]?._metadataId
      || (Array.isArray(metadataIds) ? metadataIds[0] : metadataIds)

    const scope = scopeOverride || lgdScopeByCol[targetCol] || { mode: 'auto' }
    if (scopeOverride) setLgdScopeByCol((prev) => ({ ...prev, [targetCol]: scopeOverride }))

    setLgdPanelOpen(true)
    setLgdLoading(true)
    setLgdError('')
    fetch('/api/catalogue/match-lgd', withAuthHeaders({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ values, scope }),
    }))
      .then(async (res) => {
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'LGD matching failed' }))
          const detail = err.detail
          throw new Error(
            typeof detail === 'string'
              ? detail
              : (Array.isArray(detail) ? detail.map((d) => d.msg || d).join('; ') : 'LGD matching failed'),
          )
        }
        return res.json()
      })
      .then((data) => {
        const matches = data.matches || {}
        rememberLgdScope(targetCol, data)
        const filled = applyLgdMatchRows(targetCol, rows, matches)
        let persistList
        if (targetCol === TITLE_PLACES_COLUMN) {
          persistList = titlePlacePersistTargets(filled)
        } else {
          const targets = columnPersistTargets(colMeta).map((t) => ({
            ...t,
            name: t.name || targetCol,
          }))
          persistList = targets.length
            ? targets
            : (metaId && !String(metaId).startsWith('pending-')
              ? [{ name: targetCol, _metadataId: metaId }]
              : [])
        }
        if (persistList.length) {
          persistTargets(persistList, filled, { markSavedName: targetCol })
        }
      })
      .catch((e) => setLgdError(e.message))
      .finally(() => setLgdLoading(false))
  }

  const titlePlacesNeedSuggest = useMemo(() => {
    if (!titlePlaceNames.length || titlePlacesDismissed) return false
    const rows = columnCodes[TITLE_PLACES_COLUMN] || []
    if (!rows.length) return true
    // Hide banner once steward has filled any LGD code for title places.
    return !rows.some((r) => {
      const c = String(r?.code || '').trim()
      return c && c !== '-'
    })
  }, [titlePlaceNames, titlePlacesDismissed, columnCodes])

  const suggestTitlePlacesLgd = () => {
    if (!titlePlaceNames.length || titlePlacesLgdLoading) return
    const seedTargets = titlePlacePersistTargets(
      titlePlaceNames.map((value) => ({ value, code: '', definition: '' })),
    )
    if (!seedTargets.length) {
      setTitlePlacesLgdError('Publish a metadata group before suggesting LGD for title places.')
      return
    }
    const metaId = seedTargets[0]._metadataId
    const rows = titlePlaceNames.map((value) => ({
      value,
      code: '',
      definition: '',
    }))
    const placeFlags = lgdFlagsFromNameHits(titlePlaceNames, titlePlaceNameHits)
    if (!placeFlags.lgd_matchable) {
      setTitlePlacesLgdError('Title place names did not match LGD.')
      return
    }
    const districtCol = {
      name: TITLE_PLACES_COLUMN,
      concept: TITLE_PLACES_COLUMN,
      note: 'Place names from table titles',
      codes: rows,
      _metadataId: metaId,
      ...placeFlags,
    }
    setClassifiedColumns((prev) => {
      if (prev.some((c) => c.name === TITLE_PLACES_COLUMN)) {
        return prev.map((c) => (c.name === TITLE_PLACES_COLUMN
          ? { ...c, codes: rows, _metadataId: c._metadataId || metaId, ...placeFlags }
          : c))
      }
      return [districtCol, ...prev]
    })
    setColumnCodes((prev) => ({ ...prev, [TITLE_PLACES_COLUMN]: cloneCodeRows(rows) }))
    setSelectedCol(TITLE_PLACES_COLUMN)
    setTitlePlacesLgdLoading(true)
    setTitlePlacesLgdError('')
    setLgdPanelOpen(true)
    // Seed every district folder group (empty codes); filled LGD follows match.
    persistTargets(seedTargets, rows, { markSavedName: TITLE_PLACES_COLUMN })
    fetch('/api/catalogue/match-lgd', withAuthHeaders({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        values: titlePlaceNames,
        scope: lgdScopeByCol[TITLE_PLACES_COLUMN] || { mode: 'auto' },
      }),
    }))
      .then(async (res) => {
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: 'LGD matching failed' }))
          const detail = err.detail
          throw new Error(
            typeof detail === 'string'
              ? detail
              : (Array.isArray(detail) ? detail.map((d) => d.msg || d).join('; ') : 'LGD matching failed'),
          )
        }
        return res.json()
      })
      .then((data) => {
        const matches = data.matches || {}
        rememberLgdScope(TITLE_PLACES_COLUMN, data)
        const filled = applyLgdMatchRows(TITLE_PLACES_COLUMN, rows, matches)
        // Fan out filled LGD to each folder group (filtered to that group's places).
        persistTargets(
          titlePlacePersistTargets(filled),
          filled,
          { markSavedName: TITLE_PLACES_COLUMN },
        )
        setTitlePlacesDismissed(true)
      })
      .catch((e) => {
        setTitlePlacesLgdError(e.message)
        setLgdError(e.message)
      })
      .finally(() => setTitlePlacesLgdLoading(false))
  }

  const selectHarmoniseEntry = (id) => setOpenRule(id)
  const toggleHarmoniseSkip = (id) => setRuleState((prev) => ({ ...prev, [id]: prev[id] === 'skip' ? undefined : 'skip' }))
  const verifyAndSaveHarmoniseEntry = (entry, rows) => {
    // Matcher eval/tune: do not persist steward NCO value aliases.
    persistHarmoniseEntry(entry, rows, { learnAliases: false })
    setAliasVerified((prev) => {
      const next = { ...prev, [entry.id]: true }
      // Club verify covers every related table in one action.
      ;(entry.members || []).forEach((m) => { next[m.id] = true })
      const remaining = clubHarmoniseEntries(classifiedColumns).filter((club) => {
        if (club.id === entry.id) return false
        if (ruleState[club.id] === 'skip') return false
        if (next[club.id]) return false
        return true
      })
      if (remaining[0]) setOpenRule(remaining[0].id)
      return next
    })
    setHarmDirty((prev) => ({ ...prev, [entry.id]: false }))
  }

  const cardClass = 'overflow-hidden rounded-[10px] border border-line bg-white'
  const showClassifyBody = canOpenHarmonisation
  // Title-place LGD offer must not require pre-existing classification columns —
  // marriage stacks often have District places in titles only; Suggest LGD
  // creates the District column.
  const showTitlePlacesBanner = !loading && !loadError && titlePlacesNeedSuggest
  const onClassificationPage = phase === 'classification'
  const onHarmonisationPage = phase === 'harmonisation'

  const proceedToHarmonisation = () => {
    setHarmoniseConfirm(null)
    setHighlightIncomplete(false)
    onPhaseChange?.('harmonisation')
  }

  const dismissHarmoniseConfirm = () => {
    const summary = buildIncompleteSummary()
    const firstIncomplete = summary.columnDetails[0]?.name
    if (firstIncomplete) setSelectedCol(firstIncomplete)
    setHighlightIncomplete(true)
    setHarmoniseConfirm(null)
  }

  const attemptGoToHarmonisation = () => {
    if (!canOpenHarmonisation) return
    if (classificationComplete) {
      proceedToHarmonisation()
      return
    }
    const summary = buildIncompleteSummary()
    const n = summary.incompleteColumns
    setHarmoniseConfirm({
      title: 'Classification is incomplete',
      body: (
        <div className="flex flex-col gap-2">
          <p className="m-0">
            You can still continue to harmonisation, but{' '}
            <span className="font-semibold text-ink">
              {n} column{n === 1 ? '' : 's'}
            </span>
            {' '}{n === 1 ? 'is' : 'are'} not completely filled.
          </p>
          <p className="m-0 text-[13px] text-[#8E9398]">
            Go back to highlight those columns.
          </p>
        </div>
      ),
    })
  }

  useEffect(() => {
    onRegisterGoToHarmonisation?.(attemptGoToHarmonisation)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canOpenHarmonisation, classificationComplete, columnCodes, classifiedColumns])

  return (
    <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-4">
      {loading && (
        <div className={`${cardClass} p-[18px]`}>Loading classified columns…</div>
      )}

      {!loading && loadError && (
        <div className={`${cardClass} p-[18px]`}>Couldn&apos;t load classifications: {loadError}</div>
      )}

      {!loading && !loadError && classifiedColumns.length === 0 && !showTitlePlacesBanner && (
        <div className={`${cardClass} p-[18px]`}>No classification columns found for this dataset.</div>
      )}

      {onClassificationPage && showTitlePlacesBanner && (
        <div className="rounded-lg border border-line bg-[#FBF9F4] px-4 py-3.5">
          <p className="m-0 text-[13.5px] leading-snug text-ink">
            Found these place names in table titles:{' '}
            <span className="font-semibold">{titlePlaceNames.join(', ')}</span>.
            Would you like to fill LGD codes and definitions for these?
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2.5">
            <Button
              type="button"
              variant="primary"
              disabled={titlePlacesLgdLoading}
              onClick={suggestTitlePlacesLgd}
            >
              {titlePlacesLgdLoading ? 'Suggesting LGD…' : 'Suggest LGD'}
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={titlePlacesLgdLoading}
              onClick={() => setTitlePlacesDismissed(true)}
            >
              Dismiss
            </Button>
            {titlePlacesLgdError ? (
              <span className="text-[12.5px] text-[#a15c00]">{titlePlacesLgdError}</span>
            ) : null}
          </div>
        </div>
      )}

      {onClassificationPage && showClassifyBody && (
        <div className={cardClass}>
          <ColumnChipGrid
            columns={classifiedColumns}
            selectedCol={selectedCol}
            onSelect={setSelectedCol}
            saving={saving}
            incompleteNames={incompleteColumnNames}
            highlightIncomplete={highlightIncomplete}
            skippedNames={skippedColumns}
            fillAllAiLoading={fillAllAiLoading}
            fillAiBusy={fillAiLoading}
            fillAllAiError={fillAiError}
            canFillAll={classifiedColumns.some((c) => !skippedColumns.has(c.name) && (columnCodes[c.name] || []).length > 0)}
            onFillAllAi={fillAllDefinitionsWithAi}
            onApplySkippedColumns={applySkippedColumns}
          />
          {activeColumn && (
            <CodeListEditor
              column={activeColumn}
              codes={activeCodes}
              dirty={columnDirty}
              skipped={skippedColumns.has(activeColumn.name)}
              onUnskip={() => unskipColumn(activeColumn.name)}
              fillAiLoading={fillAiLoading}
              fillAiError={fillAllAiLoading ? '' : fillAiError}
              onFillAi={() => fillDefinitionsWithAi({
                allowOccupation: isOccupationColumn(activeColumn.name),
              })}
              ncoLoading={ncoLoading}
              ncoError={ncoError}
              ncoRetrievalMode={ncoRetrievalMode}
              ncoMatches={ncoMatches}
              ncoStage={ncoStage}
              ncoProgress={ncoProgress}
              ncoWaitingMessage={ncoWaitingMessage}
              ncoPanelOpen={ncoPanelOpen}
              onSuggestNco={suggestNcoCodes}
              onStopWaitingNco={stopWaitingNco}
              lgdLoading={lgdLoading}
              lgdError={lgdError}
              lgdMatches={lgdMatches}
              lgdPanelOpen={lgdPanelOpen}
              onSuggestLgd={() => suggestLgdCodes()}
              lgdScope={(selectedCol && lgdScopeByCol[selectedCol]) || null}
              lgdScopeResult={(selectedCol && lgdScopeResultByCol[selectedCol]) || null}
              lgdAvailableStates={lgdAvailableStates}
              onChangeLgdScope={(scope) => suggestLgdCodes(scope)}
              onPickLgdCandidate={pickLgdCandidate}
              onConfirmNcoPicks={confirmNcoPicks}
              onClearNcoPick={clearNcoPick}
              onNcoPreviewClose={closeNcoPreview}
              ncoPicks={getSuggestSnapshot(metadataIdList()).columns?.[activeColumn.name]?.picks || {}}
              onNcoPicksChange={(picks) => setSuggestPicks(metadataIdList(), activeColumn.name, picks)}
              onCodeFieldChange={setCodeField}
              onSave={saveColumnCodes}
              highlightIncomplete={highlightIncomplete}
              ncoNeedsStandard={ncoNeedsStandard}
              onGoNcoSettings={goClassificationSettings}
              classificationStandardName={
                standardNameForId(standardIdForColumn(activeColumn.name))
                || classificationStandardName
              }
              classificationStandards={usableStandards}
              selectedStandardId={standardIdForColumn(activeColumn.name)}
              onClassificationStandardChange={(id) => {
                const raw = String(id || '').trim()
                if (!raw) {
                  setColumnStandardId((prev) => {
                    const next = { ...prev }
                    delete next[activeColumn.name]
                    return next
                  })
                } else {
                  setColumnStandardId((prev) => ({
                    ...prev,
                    [activeColumn.name]: Number(raw),
                  }))
                  setClassificationStandardName(standardNameForId(raw))
                }
                // Selection change invalidates prior suggestion run for this column
                // (not confirmed codes/definitions). Clear the store too, or the
                // next store notify re-adds the old catalogue's matches.
                discardSuggestColumn(metadataIdList(), activeColumn.name, {
                  fetchImpl: fetch,
                  authInit: withAuthHeaders(),
                })
                setSuggestionSourceStandardId((prev) => {
                  const next = { ...prev }
                  delete next[activeColumn.name]
                  return next
                })
                setNcoMatchesByCol((prev) => {
                  const next = { ...prev }
                  delete next[activeColumn.name]
                  return next
                })
              }}
            />
          )}
        </div>
      )}

      {onHarmonisationPage && showClassifyBody && (
        <HarmonisePanel
          classifiedColumns={classifiedColumns}
          columnCodes={columnCodes}
          harmoniseClubs={harmoniseClubs}
          harmRows={harmRows}
          savedCodes={savedCodes}
          openRule={openRule}
          onSelectEntry={selectHarmoniseEntry}
          ruleState={ruleState}
          onToggleSkip={toggleHarmoniseSkip}
          aliasVerified={aliasVerified}
          harmDirty={harmDirty}
          ncoMatchesByCol={ncoMatchesByCol}
          lgdMatchesByCol={lgdMatchesByCol}
          skippedNames={skippedColumns}
          onVerifyAndSave={verifyAndSaveHarmoniseEntry}
          onSaveChanges={persistHarmoniseEntry}
          onFieldChange={setHarmField}
        />
      )}

      <div className="flex items-center justify-between gap-3.5">
        {onClassificationPage ? (
          noClassificationColumns ? (
            <>
              <span className="min-w-0 text-[13px] text-[#8E9398]">
                {publishError
                  ? publishError
                  : 'No classification columns for this dataset — continue to publish.'}
              </span>
              <Button
                className="flex-none"
                disabled={publishing}
                onClick={publishRelease}
              >
                {publishing ? 'Continuing…' : (
                  <span className="inline-flex items-center gap-1.5">
                    Continue to publish
                    <ArrowRight className="h-4 w-4" strokeWidth={2} aria-hidden />
                  </span>
                )}
              </Button>
            </>
          ) : (
            <>
              <span className="min-w-0 text-[13px] text-[#8E9398]">
                {classificationComplete
                  ? 'All codes and definitions are filled — continue to verify related tables.'
                  : 'You can continue anytime. Empty codes or definitions will ask for confirmation.'}
              </span>
              <Button
                className="flex-none"
                disabled={!canOpenHarmonisation}
                onClick={attemptGoToHarmonisation}
              >
                <span className="inline-flex items-center gap-1.5">
                  Continue to harmonisation
                  <ArrowRight className="h-4 w-4" strokeWidth={2} aria-hidden />
                </span>
              </Button>
            </>
          )
        ) : (
          <>
            <span className="min-w-0 text-[13px] text-[#8E9398]">
              {publishError
                ? publishError
                : classReady
                  ? 'Catalogue already saved — continue to the publication confirmation.'
                  : ''}
            </span>
            <Button className="flex-none" disabled={publishing} onClick={publishRelease}>
              {publishing ? 'Continuing…' : (
                <span className="inline-flex items-center gap-1.5">
                  Continue to publish
                  <ArrowRight className="h-4 w-4" strokeWidth={2} aria-hidden />
                </span>
              )}
            </Button>
          </>
        )}
      </div>

      {harmoniseConfirm && (
        <ConfirmDialog
          title={harmoniseConfirm.title}
          body={harmoniseConfirm.body}
          continueLabel="Continue anyway"
          onCancel={dismissHarmoniseConfirm}
          onContinue={proceedToHarmonisation}
        />
      )}

      {publishConfirm && (
        <ConfirmDialog
          title={publishConfirm.title}
          body={publishConfirm.body}
          continueLabel="Publish anyway"
          onCancel={() => setPublishConfirm(null)}
          onContinue={runPublish}
        />
      )}
    </div>
  )
}