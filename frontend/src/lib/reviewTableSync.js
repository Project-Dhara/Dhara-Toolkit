// Pure helpers that keep Preview's saved table edits consistent with the
// server: refetch merging, revision fields, Continue payloads, and the
// three-way rebase behind "Merge my changes". No React here so node tests
// can import it directly.

export const REVIEW_PROTOCOL_HEADER = 'X-Dhara-Review-Protocol'
export const REVIEW_PROTOCOL_VERSION = '2'

/** One id per tab, in memory only (never shared across tabs). */
export function createClientInstanceId() {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID()
    }
  } catch {
    /* fall through */
  }
  return `tab-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

/** Server revision for a table as received from /result (0 when never edited). */
export function tableReviewRev(table) {
  const rev = Number(table?.review_rev)
  return Number.isInteger(rev) && rev >= 0 ? rev : 0
}

/**
 * Refetch result → displayed tables. Tables with a pending (in-flight) or
 * failed save keep the local copy; everything else takes the server copy.
 */
export function mergeRefetchedTables(serverTables, localTables, pendingIds) {
  const server = Array.isArray(serverTables) ? serverTables : []
  const keep = pendingIds instanceof Set ? pendingIds : new Set(pendingIds || [])
  if (!keep.size) return server
  const localById = new Map((localTables || []).map((t) => [String(t?.table_id), t]))
  return server.map((t) => {
    const id = String(t?.table_id)
    if (keep.has(id) && localById.has(id)) return localById.get(id)
    return t
  })
}

/** Continue is blocked only when a save actually failed. */
export function continueBlockedReason(failedIds) {
  const size = failedIds instanceof Set ? failedIds.size : (failedIds || []).length
  return size > 0 ? 'Some edits could not be saved' : null
}

/** Revision fields + body for one PATCH. */
export function buildPatchBody(edits, { baseRev, editSeq, clientInstanceId }) {
  return {
    ...(edits || {}),
    base_rev: baseRev,
    edit_seq: editSeq,
    client_instance_id: clientInstanceId,
  }
}

/** One Continue table entry (same overlay keys as today plus merges + rev). */
export function buildContinueTableEntry(t, reviewRev) {
  const entry = {
    table_id: t.table_id,
    title: t.title ?? null,
    rows: t.rows,
    columns: t.columns,
    classification: t.classification,
    human_review_needed: t.human_review_needed,
    human_review_reason: t.human_review_reason,
    semantic_status: t.semantic_status,
    review_rev: reviewRev,
  }
  if (Array.isArray(t.cell_merges)) entry.cell_merges = t.cell_merges
  if (typeof t.cell_merges_explicit === 'boolean') {
    entry.cell_merges_explicit = t.cell_merges_explicit
  }
  return entry
}

function same(a, b) {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

const SIMPLE_FIELDS = [
  'title',
  'classification',
  'human_review_needed',
  'human_review_reason',
  'semantic_status',
]

function bodyOf(t) {
  return {
    rows: Array.isArray(t?.rows) ? t.rows : [],
    cell_merges: Array.isArray(t?.cell_merges) ? t.cell_merges : [],
    cell_merges_explicit: Boolean(t?.cell_merges_explicit),
  }
}

function rowShape(rows) {
  return (rows || []).map((r) => (Array.isArray(r) ? r.length : -1))
}

function columnCount(t) {
  return Array.isArray(t?.columns) ? t.columns.length : 0
}

/**
 * Three-way rebase of a local edit onto the latest saved table.
 *
 * Returns ``{ canMerge, table, conflicts }``. ``conflicts`` lists field names
 * ("title", "columns", "body", …) that changed differently on both sides; they
 * are never auto-resolved. ``body`` (rows + cell merges) always moves as one
 * unit, cell-by-cell only when both sides kept the same shape and merges.
 */
export function rebaseTableEdit(base, local, server) {
  if (!base || !local || !server) {
    return { canMerge: false, table: null, conflicts: [] }
  }
  const out = { ...server }
  const conflicts = []

  for (const f of SIMPLE_FIELDS) {
    const lc = !same(local[f], base[f])
    const sc = !same(server[f], base[f])
    if (lc && !sc) out[f] = local[f]
    else if (lc && sc && !same(local[f], server[f])) conflicts.push(f)
  }

  const lCols = !same(local.columns, base.columns)
  const sCols = !same(server.columns, base.columns)
  const bBody = bodyOf(base)
  const lBodyV = bodyOf(local)
  const sBodyV = bodyOf(server)
  const lBody = !same(lBodyV, bBody)
  const sBody = !same(sBodyV, bBody)
  const lColCount = columnCount(local) !== columnCount(base)
  const sColCount = columnCount(server) !== columnCount(base)

  // A column-count change reshapes every row: it cannot be mixed with the
  // other side's body edits.
  const reshaped = (lColCount && sBody) || (sColCount && lBody)
  if (reshaped && !(same(local.columns, server.columns) && same(lBodyV, sBodyV))) {
    conflicts.push('columns', 'body')
    return { canMerge: true, table: out, conflicts: [...new Set(conflicts)] }
  }

  if (lCols && !sCols) out.columns = local.columns
  else if (lCols && sCols && !same(local.columns, server.columns)) conflicts.push('columns')

  if (lBody && !sBody) {
    Object.assign(out, lBodyV)
  } else if (lBody && sBody && !same(lBodyV, sBodyV)) {
    const sameShape = same(rowShape(lBodyV.rows), rowShape(bBody.rows))
      && same(rowShape(sBodyV.rows), rowShape(bBody.rows))
      && same(lBodyV.cell_merges, sBodyV.cell_merges)
      && lBodyV.cell_merges_explicit === sBodyV.cell_merges_explicit
    if (!sameShape) {
      conflicts.push('body')
    } else {
      let cellConflict = false
      const rows = bBody.rows.map((row, i) => (Array.isArray(row) ? row : []).map((cell, j) => {
        const l = lBodyV.rows[i][j]
        const s = sBodyV.rows[i][j]
        const lc = !same(l, cell)
        const sc = !same(s, cell)
        if (lc && sc && !same(l, s)) cellConflict = true
        return lc ? l : s
      }))
      if (cellConflict) conflicts.push('body')
      else Object.assign(out, { ...sBodyV, rows })
    }
  }

  return { canMerge: true, table: out, conflicts: [...new Set(conflicts)] }
}

export const UNIT_LABELS = {
  title: 'Title',
  classification: 'Classification',
  human_review_needed: 'Review flag',
  human_review_reason: 'Review reason',
  semantic_status: 'Status',
  columns: 'Column headers',
  body: 'Table rows and merged cells',
}

/** Units changed by this tab vs. kept from the other save (for the confirm step). */
export function describeRebase(base, local, server) {
  const changed = (a, b, unit) => (unit === 'body' ? !same(bodyOf(a), bodyOf(b)) : !same(a?.[unit], b?.[unit]))
  const units = [...SIMPLE_FIELDS, 'columns', 'body']
  return {
    yours: units.filter((u) => changed(local, base, u)),
    kept: units.filter((u) => changed(server, base, u) && !changed(local, base, u)),
  }
}

/**
 * Apply per-unit choices (``'local'`` | ``'server'``) to a rebase result.
 * Returns null until every conflict has a choice. Coupled columns + body
 * conflicts always take the same side.
 */
export function resolveRebaseConflicts(rebase, local, server, choices = {}) {
  if (!rebase?.table) return null
  const out = { ...rebase.table }
  const coupled = rebase.conflicts.includes('columns') && rebase.conflicts.includes('body')
  for (const unit of rebase.conflicts) {
    const pick = coupled && (unit === 'columns' || unit === 'body')
      ? (choices.body || choices.columns)
      : choices[unit]
    if (pick !== 'local' && pick !== 'server') return null
    const src = pick === 'local' ? local : server
    if (unit === 'body') Object.assign(out, bodyOf(src))
    else out[unit] = src?.[unit]
  }
  return out
}

/** Overlay fields to resend after a rebase (same keys the editor saves). */
export function overlayFromTable(t) {
  const out = {}
  for (const f of SIMPLE_FIELDS) {
    if (f in (t || {})) out[f] = t[f]
  }
  if (Array.isArray(t?.columns)) out.columns = t.columns
  if (Array.isArray(t?.rows)) out.rows = t.rows
  if (Array.isArray(t?.cell_merges)) out.cell_merges = t.cell_merges
  if (typeof t?.cell_merges_explicit === 'boolean') {
    out.cell_merges_explicit = t.cell_merges_explicit
  }
  return out
}
