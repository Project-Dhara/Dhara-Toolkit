// Pure (no-React) helpers for Classify.jsx: collapsing/aliasing classification
// columns across metadata groups and code-row shape helpers. Extracted from
// Classify.jsx so the component file holds only UI/state.

// The classified columns (name/concept/note + code list) come from the real
// metadata-excel classification sheets, fetched by Classify.jsx — see
// backend/catalogue/classifications.py::get_metadata_group_classifications and
// backend/metadata/metadata_excel.py::parse_classifications. Code and
// definition are editable (a steward may want to rename/annotate them);
// value is what was actually found in the source data, so it stays fixed.

const OCCUPATION_ID_TOKENS = new Set(['id', 'code', 'number', 'no', 'num', 'key'])

/** Occupation and job columns are classified with NCO, not as a generic code list. */
export function isOccupationColumn(name) {
  const raw = String(name || '')
  if (/occupat/i.test(raw)) return true
  const tokens = raw.toLowerCase().split(/[^a-z]+/).filter(Boolean)
  if (!tokens.includes('job') && !tokens.includes('jobs')) return false
  return !tokens.some((token) => OCCUPATION_ID_TOKENS.has(token))
}

/** Industry / activity / NIC columns use the selected classification standard (NIC). */
export function isIndustryColumn(name) {
  const raw = String(name || '')
  if (!raw) return false
  if (isOccupationColumn(raw)) return false
  if (/\bnic\b/i.test(raw)) return true
  if (/industr/i.test(raw)) return true
  if (/economic[\s_-]*activ/i.test(raw)) return true
  const tokens = raw.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)
  return tokens.some((t) =>
    t === 'industry' || t === 'industries' || t === 'activity' || t === 'activities' || t === 'nic',
  )
}

/**
 * Display-only header shortcut for industry / NIC columns (mirrors backend
 * ``_is_industry_display_name``). "Economic activity" and a lone
 * "activity"/"activities" get no shortcut; they rely on value probing.
 * Does not change ``isIndustryColumn`` (Suggest availability).
 */
const INDUSTRY_ID_TOKENS = new Set(['id', 'ids', 'uuid', 'guid'])

export function isIndustryDisplayColumn(name) {
  const tokens = String(name || '').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)
  if (tokens.some((t) => INDUSTRY_ID_TOKENS.has(t))) return false
  return tokens.some((t) => t.startsWith('industr') || t === 'nic')
}

/** Non-qualifying catalogues whose probe found at least one hit ("weak match"). */
export function partialCandidatesForColumn(column) {
  const list = column?.partial_candidates
  return Array.isArray(list) ? list : []
}

/** Columns eligible for Suggest under the active classification standard. */
export function columnOffersClassificationSuggest(name, column = null) {
  // Occupation / industry headers always get Suggest (same as backend chip filter),
  // even when the values probe marks matchable=false — e.g. MOTHER'S_OCCUPATION
  // with the same labels as Occupation must not lose the NCO button.
  if (isOccupationColumn(name) || isIndustryColumn(name)) return true

  // Values-based probe for other headers.
  if (column && typeof column === 'object') {
    if (column.matchable === true) return true
    if (Array.isArray(column.suggest_candidates) && column.suggest_candidates.length > 0) {
      return true
    }
    // Weak-match standards: the steward may still choose to run Suggest.
    if (partialCandidatesForColumn(column).length > 0) return true
    // Explicit false from probe → not Suggest-eligible (manual coding still OK).
    if (column.matchable === false && Array.isArray(column.suggest_candidates)) {
      return false
    }
  }
  return false
}

/**
 * Classify display rule (mirrors backend ``_is_classify_display_column``).
 * Structural / value-shape exclusions run first (``isNonClassificationColumn``
 * and the backend filters); then header exemptions (occupation, industry/NIC),
 * value probe (matchable / suggest_candidates, LGD), partial-hit retention.
 */
export function columnOffersClassifyChip(column) {
  if (!column || typeof column !== 'object') return false
  const name = column.name
  if (isOccupationColumn(name) || isIndustryDisplayColumn(name)) return true
  if (column.matchable === true) return true
  if (Array.isArray(column.suggest_candidates) && column.suggest_candidates.length > 0) {
    return true
  }
  if (columnOffersLgdSuggest(name, column.codes)) return true
  if (Number(column.best_hits) >= 1) return true
  if (partialCandidatesForColumn(column).length > 0) return true
  // No probe metadata yet (legacy payloads): keep occupation/industry headers only.
  if (column.matchable == null && !Array.isArray(column.suggest_candidates)) {
    return isOccupationColumn(name) || isIndustryColumn(name)
  }
  return false
}

/** Probe candidates for a column (config keys like nco_2015). */
export function suggestCandidatesForColumn(column) {
  const list = column?.suggest_candidates
  return Array.isArray(list) ? list : []
}

/**
 * Catalogues shown in the Suggest dropdown for a column.
 *
 * Occupation headers always get every usable standard (NCO + NICs). A values
 * probe often ranks only NCO for ``Occupation`` while ``MOTHER'S_OCCUPATION``
 * with empty probe candidates fell back to the full list — same labels must
 * see the same picker options.
 */
export function standardsForSuggestPicker(column, usableStandards) {
  const list = usableStandards || []
  if (isOccupationColumn(column?.name)) return list
  const probed = resolveSuggestStandards(column, list)
  if (probed.length > 0) return probed
  const weak = resolveSuggestStandards(
    { suggest_candidates: partialCandidatesForColumn(column) },
    list,
  )
  if (!weak.length) return list
  const weakIds = new Set(weak.map((s) => Number(s.id)))
  return list.map((s) => (weakIds.has(Number(s.id)) ? { ...s, weak_match: true } : s))
}

/**
 * Map probe config keys → usable Settings standards (by config_key / name).
 * Returns [] when none of the probe winners are activated in Settings.
 */
export function resolveSuggestStandards(column, usableStandards) {
  const candidates = suggestCandidatesForColumn(column)
  const standards = usableStandards || []
  if (!candidates.length || !standards.length) return []
  const out = []
  const seen = new Set()
  for (const c of candidates) {
    const key = String(c.standard_id || c.config_key || '').trim().toLowerCase()
    const nameHint = String(c.name || '').trim().toLowerCase()
    const hit = standards.find((s) => {
      const ck = String(s.config_key || '').trim().toLowerCase()
      if (key && ck && ck === key) return true
      const sn = String(s.name || '').trim().toLowerCase()
      if (nameHint && sn && sn === nameHint) return true
      if (key && sn.replace(/\s+/g, '_').includes(key.replace(/_/g, ''))) return true
      return false
    })
    if (hit && !seen.has(Number(hit.id))) {
      seen.add(Number(hit.id))
      out.push({
        ...hit,
        hit_rate: c.hit_rate,
        hits: c.hits,
        attempted: c.attempted,
        probe_path: c.path,
      })
    }
  }
  return out
}

/**
 * Clear suggestion-selection when prior pick is no longer in suggest_candidates.
 * Preserves confirmed code/definition rows; only drops unconfirmed Suggest maps.
 */
export function applyStaleSuggestSelection({
  column,
  columnStandardId,
  suggestionSourceStandardId,
  ncoMatchesByCol,
  usableStandards,
}) {
  const name = column?.name
  if (!name) {
    return {
      columnStandardId,
      suggestionSourceStandardId,
      ncoMatchesByCol,
      cleared: false,
    }
  }
  const resolved = resolveSuggestStandards(column, usableStandards)
  const allowedIds = new Set(resolved.map((s) => Number(s.id)))
  const selected = columnStandardId?.[name]
  const source = suggestionSourceStandardId?.[name]
  let nextColStd = columnStandardId
  let nextSource = suggestionSourceStandardId
  let nextMatches = ncoMatchesByCol
  let cleared = false

  const dropSelection = (fieldMap, key) => {
    if (!fieldMap || fieldMap[key] == null) return fieldMap
    if (allowedIds.has(Number(fieldMap[key]))) return fieldMap
    const copy = { ...fieldMap }
    delete copy[key]
    cleared = true
    return copy
  }

  nextColStd = dropSelection(nextColStd, name)
  nextSource = dropSelection(nextSource, name)

  // Unconfirmed Suggest matches only — confirmed codes live in columnCodes.
  if (
    source != null
    && !allowedIds.has(Number(source))
    && nextMatches
    && nextMatches[name]
  ) {
    nextMatches = { ...nextMatches }
    delete nextMatches[name]
    cleared = true
  }

  // Auto-select when exactly one qualifier and nothing selected yet.
  if (resolved.length === 1 && (nextColStd?.[name] == null)) {
    nextColStd = { ...(nextColStd || {}), [name]: Number(resolved[0].id) }
  }

  return {
    columnStandardId: nextColStd,
    suggestionSourceStandardId: nextSource,
    ncoMatchesByCol: nextMatches,
    cleared,
    autoSelectedId: resolved.length === 1 ? Number(resolved[0].id) : null,
    requireExplicitPick: resolved.length > 1,
  }
}

const LGD_ID_TOKENS = new Set(['id', 'code', 'number', 'no', 'num', 'key'])
const LGD_NAME_RE = /(?:^|_)(?:state|district|sub[_\s-]?districts?|tehsils?|taluks?|blocks?|villages?|wards?|local[_\s-]?bod(?:y|ies)|municipalit(?:y|ies)|corporations?|cantonments?|panchayats?|lgd)(?:_|$)/i

/** Geography / admin columns are classified with LGD (explorer Directory.search). */
export function isLgdColumn(name) {
  const raw = String(name || '').trim()
  if (!raw) return false
  if (isOccupationColumn(raw)) return false
  if (/lgd/i.test(raw)) return true
  if (!LGD_NAME_RE.test(raw) && !LGD_NAME_RE.test(raw.replace(/\s+/g, '_'))) return false
  const tokens = raw.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)
  // Bare id/code columns are not value lists to match against names.
  if (tokens.length <= 2 && tokens.some((token) => LGD_ID_TOKENS.has(token))) {
    const geo = tokens.some((t) =>
      /^(state|district|subdistrict|tehsil|taluk|block|village|ward|municipality|corporation|cantonment|panchayat|lgd)$/.test(t)
      || t === 'local' || t === 'body' || t === 'bodies',
    )
    if (geo && tokens.some((token) => LGD_ID_TOKENS.has(token))) return false
  }
  return true
}

/** Compact form for alias / keyword checks (M.C.D. → mcd). */
function compactLgdToken(text) {
  return String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '')
}

const LGD_VALUE_PHRASE_RE = /\b(?:local\s*bod(?:y|ies)|municipal(?:ity|ities)?|corporations?|councils?|panchayats?|cantonments?|wards?|districts?|tehsils?|taluks?|villages?|sub[-\s]?districts?)\b/i

const LGD_VALUE_COMPACT_ABBREVS = new Set([
  'mcd', 'ndmc', 'edmc', 'sdmc', 'dmc', 'ncmc', 'mcg', 'ulb',
])

/**
 * True when code-list values look like local bodies / admin geography
 * (e.g. Table10.4 Agency: M.C.D., N.D.M.C, New Delhi Municipal Council).
 * Does not treat every "Agency" header as LGD by name alone.
 */
export function valuesLookLikeLgd(codes) {
  const distinct = []
  const seen = new Set()
  for (const row of codes || []) {
    const v = String(row?.value ?? '').trim()
    if (!v) continue
    const key = v.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    distinct.push(v)
  }
  if (!distinct.length) return false

  let hits = 0
  for (const value of distinct) {
    if (LGD_VALUE_PHRASE_RE.test(value)) {
      hits += 1
      continue
    }
    const compact = compactLgdToken(value)
    if (compact && LGD_VALUE_COMPACT_ABBREVS.has(compact)) {
      hits += 1
    }
  }

  if (hits >= 2) return true
  if (distinct.length >= 3 && hits / distinct.length >= 0.4) return true
  return false
}

/** Show Suggest LGD when the header is geo-named or the values look like LGD entities. */
export function columnOffersLgdSuggest(name, codes) {
  if (isOccupationColumn(name)) return false
  return isLgdColumn(name) || valuesLookLikeLgd(codes)
}

/**
 * A real catalogue code from a classification standard: NCO (1–4 digits,
 * optionally dotted like 7212.0100) or NIC (2008 subclass is 5 digits,
 * 2025 is 6; sections are single letters A–V).
 */
export function isStandardCode(code) {
  const s = String(code ?? '').trim()
  if (!s) return false
  return /^\d{1,4}(?:\.\d+)*$/.test(s) || /^\d{5,6}$/.test(s) || /^[A-V]$/.test(s)
}

export function rowMapped(row) {
  return Boolean(String(row?.code || '').trim()) && Boolean(String(row?.definition || '').trim())
}

/** Prefer a real code; clear identity placeholders only when still unfilled. */
function sanitizeCode(code, value, definition = '') {
  const c = String(code ?? '').trim()
  const v = String(value ?? '').trim()
  if (!c) return ''
  // code === value with no definition yet → leftover auto-fill, not steward work.
  if (v && c.toLowerCase() === v.toLowerCase() && !String(definition ?? '').trim()) return ''
  return String(code ?? '')
}

const SUGGEST_CATALOGUE_MARKERS = new Set(['nco_2015', 'nic_2008', 'nic_2025', 'lgd'])
const SUGGEST_STANDARD_MARKERS = new Set([...SUGGEST_CATALOGUE_MARKERS, 'manual'])

/** Valid stored Suggest / manual marker, or '' when missing or invalid. */
export function normalizeSuggestStandard(value) {
  const key = String(value || '').trim().toLowerCase()
  return SUGGEST_STANDARD_MARKERS.has(key) ? key : ''
}

export function isSuggestCatalogueMarker(value) {
  return SUGGEST_CATALOGUE_MARKERS.has(normalizeSuggestStandard(value))
}

/**
 * Winning valid marker for a column. Most common valid value wins.
 * Ties prefer a Suggest marker over manual, then the first stored Suggest marker.
 */
export function winningSuggestStandard(rows) {
  const counts = new Map()
  const firstIndex = new Map()
  ;(rows || []).forEach((row, index) => {
    const marker = normalizeSuggestStandard(row?.suggest_standard)
    if (!marker) return
    counts.set(marker, (counts.get(marker) || 0) + 1)
    if (!firstIndex.has(marker)) firstIndex.set(marker, index)
  })
  if (!counts.size) return ''
  let best = 0
  for (const count of counts.values()) best = Math.max(best, count)
  const tied = [...counts.keys()].filter((marker) => counts.get(marker) === best)
  const suggestTied = tied.filter((marker) => marker !== 'manual')
  if (suggestTied.length) {
    return suggestTied.sort((a, b) => firstIndex.get(a) - firstIndex.get(b))[0]
  }
  return 'manual'
}

function codeDefinitionFingerprint(rows) {
  return JSON.stringify(
    (rows || []).map((row) => [
      String(row?.value ?? '').trim().toLowerCase(),
      String(row?.code ?? '').trim(),
      String(row?.definition ?? '').trim(),
    ]),
  )
}

/** Stamp every row with one valid marker, or drop the key when the marker is blank. */
export function stampSuggestStandard(rows, marker) {
  const key = normalizeSuggestStandard(marker)
  return (rows || []).map((row) => {
    const next = { ...(row || {}) }
    if (key) next.suggest_standard = key
    else delete next.suggest_standard
    return next
  })
}

/**
 * Column marker written on Save.
 * Last Suggest run wins. A stored Suggest marker is never downgraded to manual.
 * Untouched unmarked legacy lists stay unmarked.
 */
export function resolveSuggestStandardForSave({
  rows,
  savedRows,
  lastSuggestMarker,
} = {}) {
  const last = normalizeSuggestStandard(lastSuggestMarker)
  if (isSuggestCatalogueMarker(last)) return last
  const current = winningSuggestStandard(rows)
  const saved = winningSuggestStandard(savedRows)
  if (isSuggestCatalogueMarker(current)) return current
  if (isSuggestCatalogueMarker(saved)) return saved
  if (current === 'manual' || saved === 'manual') return 'manual'
  const edited = codeDefinitionFingerprint(rows) !== codeDefinitionFingerprint(savedRows)
  if (!edited && !(savedRows || []).some((row) => normalizeSuggestStandard(row?.suggest_standard))) {
    return ''
  }
  return 'manual'
}

/** Reconcile bookkeeping carried on stored entries (origin, not-in-data flag). */
function entryMeta(row) {
  const out = {}
  if (row && row.origin) out.origin = row.origin
  if (row && row.in_current_data === false) out.in_current_data = false
  const marker = normalizeSuggestStandard(row?.suggest_standard)
  if (marker) out.suggest_standard = marker
  return out
}

export function cloneCodeRows(codes) {
  return (codes || []).map((row) => {
    const value = row.value ?? ''
    const definition = row.definition ?? ''
    return {
      code: sanitizeCode(row.code, value, definition),
      value,
      definition,
      ...entryMeta(row),
    }
  })
}

export function codesFingerprint(codes) {
  return JSON.stringify(
    [...(codes || [])]
      .map((r) => String(r.value ?? r.code ?? '').trim().toLowerCase())
      .filter(Boolean)
      .sort()
  )
}

const NEAR_DUP_JACCARD = 0.85
const NEAR_DUP_CONTAINMENT = 0.9

/** Serial / TOC / page / identifier columns must never appear as Classify chips. */
// Values-based keep decides free-text vs catalogue match — do not deny
// description/caption headers by name alone.
const NON_CLASSIFICATION_NAME_RE = /(?:^|_)(?:sl_?no|s\.?no|sr_?no|serial(?:_?no(?:umber)?)?|row_?no|index|#|record_?id|row_?id)(?:_|$)|contents?|page(?:_?no(?:umber)?)?|chapter|particulars|remarks?|notes?|list_of_tables|table_of_contents|^title$|\b(?:record\s*id|row\s*id|uuid|guid)\b|^id$/i
/** PDF placeholder headers (Col_1) and bare numeric / year leaf names. */
const PLACEHOLDER_OR_NUMERIC_COL_RE = /^(?:col|column)[_\s-]?\d+$|^unnamed(?:[:\s._-]*\d+)?$|^\d+(?:[.,]\d+)?$|^\d{4}\s*[-–/]\s*\d{2,4}$|^\(\d+\)$/i

const IDENTIFIER_COMPACT_NAMES = new Set([
  'recordid', 'rowid', 'uuid', 'guid', 'pk', 'id',
  'slno', 'sno', 'srno', 'serialno', 'serialnumber', 'rowno', 'index',
  'page', 'pages', 'pageno', 'contents', 'content', 'chapter', 'title',
])

export function isNonClassificationColumn(name) {
  const raw = String(name || '').trim()
  if (!raw) return true
  if (PLACEHOLDER_OR_NUMERIC_COL_RE.test(raw)) return true
  const normalized = normalizeColumnName(name)
  if (!normalized) return true
  if (NON_CLASSIFICATION_NAME_RE.test(normalized)) return true
  const compact = normalized.replace(/[_\-./]+/g, '')
  if (IDENTIFIER_COMPACT_NAMES.has(compact)) return true
  if (compact.endsWith('recordid') || compact.endsWith('rowid')) return true
  return false
}

function valueSet(codes) {
  return new Set(
    (codes || [])
      .map((r) => String(r?.value ?? r?.code ?? '').trim().toLowerCase())
      .filter(Boolean),
  )
}

function jaccard(a, b) {
  if (!a?.size || !b?.size) return 0
  let inter = 0
  for (const v of a) if (b.has(v)) inter += 1
  if (inter === 0) return 0
  return inter / (a.size + b.size - inter)
}

function valueSetsNearDuplicate(a, b) {
  if (!a?.size || !b?.size) return false
  if (jaccard(a, b) >= NEAR_DUP_JACCARD) return true
  let inter = 0
  for (const v of a) if (b.has(v)) inter += 1
  return inter / Math.min(a.size, b.size) >= NEAR_DUP_CONTAINMENT
}

export function normalizeColumnName(name) {
  return String(name || '')
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, '_')
}

export function pickCanonicalName(names) {
  return [...names].sort((a, b) => a.length - b.length || a.localeCompare(b))[0]
}

/** Union code lists by value; keep the first filled code/definition for each. */
export function mergeCodeLists(lists) {
  const byValue = new Map()
  for (const list of lists || []) {
    for (const row of list || []) {
      const key = String(row?.value ?? row?.code ?? '').trim().toLowerCase()
      if (!key) continue
      const prev = byValue.get(key)
      if (!prev) {
        byValue.set(key, {
          code: sanitizeCode(row.code, row.value, row.definition),
          value: row.value ?? '',
          definition: row.definition ?? '',
          ...entryMeta(row),
        })
        continue
      }
      if (!String(prev.code || '').trim() && row.code) {
        prev.code = sanitizeCode(row.code, prev.value || row.value, prev.definition || row.definition)
      }
      if (!String(prev.definition || '').trim() && row.definition) prev.definition = row.definition
      if (!normalizeSuggestStandard(prev.suggest_standard) && normalizeSuggestStandard(row.suggest_standard)) {
        prev.suggest_standard = normalizeSuggestStandard(row.suggest_standard)
      }
    }
  }
  return [...byValue.values()]
}

export function aliasKey(a) {
  return `${a?._metadataId || ''}::${a?.name || ''}`
}

/**
 * Club classification columns for the chip list:
 *  0) drop serial/TOC/page junk names
 *  1) same value set (even if names differ) → one chip, aliases for harmonise
 *  1b) near-identical value sets (Jaccard) → one chip
 *  2) same column name across metadata groups → one chip (union values), extras in harmonise
 */
export function collapseEquivalentColumns(columns) {
  const cleaned = (columns || [])
    .filter((c) => !isNonClassificationColumn(c?.name))
    .filter((c) => columnOffersClassifyChip(c))

  // Pass 1 — identical value fingerprints
  const byFp = new Map()
  cleaned.forEach((c) => {
    const fp = codesFingerprint(c.codes)
    const key = isOccupationColumn(c.name)
      ? `occ:${fp || normalizeColumnName(c.name)}`
      : (fp ? `fp:${fp}` : `solo:${c._metadataId || ''}::${normalizeColumnName(c.name)}`)
    const list = byFp.get(key) || []
    list.push(c)
    byFp.set(key, list)
  })

  const fpCollapsed = [...byFp.values()].map((list) => {
    const names = list.map((c) => c.name)
    const occNames = names.filter(isOccupationColumn)
    const name = pickCanonicalName(occNames.length ? occNames : names)
    const primary = list.find((c) => c.name === name) || list[0]
    return {
      ...primary,
      name: primary.name,
      codes: mergeCodeLists(list.map((c) => c.codes)),
      aliases: list.map((c) => ({
        name: c.name,
        _metadataId: c._metadataId,
        _groupIndex: c._groupIndex,
      })),
    }
  })

  // Pass 1b — near-duplicate value sets (redundant chips with slight value drift)
  const nearMerged = []
  const used = new Set()
  for (let i = 0; i < fpCollapsed.length; i += 1) {
    if (used.has(i)) continue
    const base = fpCollapsed[i]
    const setI = valueSet(base.codes)
    const group = [base]
    for (let j = i + 1; j < fpCollapsed.length; j += 1) {
      if (used.has(j)) continue
      const other = fpCollapsed[j]
      if (isOccupationColumn(base.name) !== isOccupationColumn(other.name)) continue
      if (!valueSetsNearDuplicate(setI, valueSet(other.codes))) continue
      used.add(j)
      group.push(other)
    }
    used.add(i)
    if (group.length === 1) {
      nearMerged.push(base)
      continue
    }
    const names = group.map((c) => c.name)
    const occNames = names.filter(isOccupationColumn)
    const name = pickCanonicalName(occNames.length ? occNames : names)
    const primary = group.find((c) => c.name === name) || group[0]
    const aliases = []
    const seen = new Set()
    group.forEach((c) => {
      const parts = c.aliases?.length
        ? c.aliases
        : [{ name: c.name, _metadataId: c._metadataId, _groupIndex: c._groupIndex }]
      parts.forEach((a) => {
        const k = aliasKey(a)
        if (!a?.name || seen.has(k)) return
        seen.add(k)
        aliases.push(a)
      })
    })
    nearMerged.push({
      ...primary,
      name: primary.name,
      codes: mergeCodeLists(group.map((c) => c.codes)),
      aliases,
    })
  }

  // Pass 2 — same normalized name across groups (even if value sets differ)
  const byName = new Map()
  nearMerged.forEach((c) => {
    const key = `${isOccupationColumn(c.name) ? 'occ' : 'col'}:${normalizeColumnName(c.name)}`
    const list = byName.get(key) || []
    list.push(c)
    byName.set(key, list)
  })

  return [...byName.values()].map((list) => {
    const primary = [...list].sort((a, b) => (b.codes?.length || 0) - (a.codes?.length || 0))[0]
    const aliases = []
    const seen = new Set()
    list.forEach((c) => {
      const parts = c.aliases?.length
        ? c.aliases
        : [{ name: c.name, _metadataId: c._metadataId, _groupIndex: c._groupIndex }]
      parts.forEach((a) => {
        const k = aliasKey(a)
        if (!a?.name || seen.has(k)) return
        seen.add(k)
        aliases.push(a)
      })
    })
    const aliasNames = [...new Set(aliases.map((a) => a.name).filter((n) => n !== primary.name))]
    return {
      ...primary,
      name: primary.name,
      codes: mergeCodeLists(list.map((c) => c.codes)),
      aliases,
      aliasNames,
    }
  })
}

export function relatedAliasCount(column) {
  const primaryKey = aliasKey({
    name: column.name,
    _metadataId: column._metadataId,
  })
  return (column.aliases || []).filter((a) => aliasKey(a) !== primaryKey).length
}

export function isPrimaryHarmoniseAlias(column, alias) {
  return (alias.name || column.name) === column.name
    && (alias._metadataId || null) === (column._metadataId || null)
}

export function flattenForHarmonise(columns) {
  const out = []
  columns.forEach((c) => {
    const aliases = c.aliases?.length
      ? c.aliases
      : [{ name: c.name, _metadataId: c._metadataId, _groupIndex: c._groupIndex }]
    const seen = new Set()
    aliases.forEach((a) => {
      const name = a.name || c.name
      const key = `${a._metadataId || ''}::${name}`
      if (seen.has(key)) return
      seen.add(key)
      out.push({
        id: key,
        name,
        metadataId: a._metadataId,
        groupIndex: a._groupIndex ?? c._groupIndex,
        sourceName: c.name,
        isAlias: !isPrimaryHarmoniseAlias(c, a),
        column: c,
      })
    })
  })
  return out
}

/**
 * One list row per chip family: primary representation + related alias members
 * that still need a single verify to push codes to every related table.
 */
export function clubHarmoniseEntries(columns) {
  const aliases = flattenForHarmonise(columns).filter((e) => e.isAlias)
  const bySource = new Map()
  for (const entry of aliases) {
    const key = entry.sourceName || entry.name
    const list = bySource.get(key) || []
    list.push(entry)
    bySource.set(key, list)
  }
  return [...bySource.entries()].map(([sourceName, members]) => ({
    id: `club:${sourceName}`,
    name: sourceName,
    sourceName,
    members,
    relatedCount: members.length,
    column: members[0]?.column,
    isAlias: true,
    isClub: true,
  }))
}

const OFFICIAL_CLASSIFICATION_SOURCES = {
  nic_2008: {
    key: 'nic_2008',
    label: 'NIC 2008',
    href: 'https://www.mospi.gov.in/uploads/documents/publicDocuments/1760616645687-nic_2008_17apr09.pdf',
  },
  nic_2025: {
    key: 'nic_2025',
    label: 'NIC 2025',
    href: 'https://www.mospi.gov.in/uploads/publications_reports/publications_reports1763457214315_c3e5d4f3-8e25-4775-85e3-ad42d571652f_NIC_2025_Final.pdf',
  },
  nco_2015: {
    key: 'nco_2015',
    label: 'NCO 2015',
    href: 'https://dge.gov.in/sites/default/files/2024-05/National_Classification_of_Occupations_Vol_I-2015.pdf',
  },
  lgd: {
    key: 'lgd',
    label: 'LGD codes',
    href: 'https://lgdirectory.gov.in/',
  },
}

function officialSourceFromName(name) {
  const n = String(name || '')
    .trim()
    .toLowerCase()
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
  if (!n) return null
  if (n === 'nic 2008' || n.includes('nic 2008')) return OFFICIAL_CLASSIFICATION_SOURCES.nic_2008
  if (n === 'nic 2025' || n.includes('nic 2025')) return OFFICIAL_CLASSIFICATION_SOURCES.nic_2025
  if (n === 'nco 2015' || n.includes('nco 2015')) return OFFICIAL_CLASSIFICATION_SOURCES.nco_2015
  if (n === 'lgd' || n === 'lgd codes' || n.includes('lgd')) return OFFICIAL_CLASSIFICATION_SOURCES.lgd
  return null
}

/**
 * Official published source for a bundled classification catalogue.
 * Prefer config_key so NIC 2008 / NIC 2025 / NCO 2015 cannot mix URLs.
 * Unknown or custom uploaded catalogues return null.
 */
export function officialClassificationSource({ configKey, name } = {}) {
  const key = String(configKey || '').trim().toLowerCase()
  if (key) return OFFICIAL_CLASSIFICATION_SOURCES[key] || null
  return officialSourceFromName(name)
}
