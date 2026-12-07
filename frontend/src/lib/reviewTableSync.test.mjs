/**
 * Node-runnable unit checks for Preview saved-edit sync helpers.
 * Run: node --experimental-detect-module src/lib/reviewTableSync.test.mjs  (from frontend/)
 */
import assert from 'node:assert/strict'
import {
  buildContinueTableEntry,
  buildPatchBody,
  continueBlockedReason,
  createClientInstanceId,
  describeRebase,
  mergeRefetchedTables,
  overlayFromTable,
  rebaseTableEdit,
  resolveRebaseConflicts,
  tableReviewRev,
} from './reviewTableSync.js'

const table = (over = {}) => ({
  table_id: 't1',
  title: 'Industries',
  columns: [{ name: 'Description' }, { name: 'Units' }],
  rows: [['Metal products', '10'], ['Machinery &', '4'], ['Transport', '']],
  cell_merges: [],
  cell_merges_explicit: false,
  classification: { cls: 'data' },
  ...over,
})

// --- refetch merge -------------------------------------------------------
{
  const local = [table({ title: 'Local edit' }), table({ table_id: 't2', title: 'Other' })]
  const server = [table({ title: 'Stale server' }), table({ table_id: 't2', title: 'Server t2' })]
  const merged = mergeRefetchedTables(server, local, new Set(['t1']))
  assert.equal(merged[0].title, 'Local edit', 'pending local edit survives a stale refetch')
  assert.equal(merged[1].title, 'Server t2', 'server copy wins when nothing is pending')
  assert.equal(mergeRefetchedTables(server, local, new Set()), server)
  assert.equal(mergeRefetchedTables(server, local, ['t2'])[1].title, 'Other')
}

// --- failed save blocks Continue -----------------------------------------
assert.equal(continueBlockedReason(new Set()), null)
assert.equal(continueBlockedReason(new Set(['t1'])), 'Some edits could not be saved')

// --- revision fields -----------------------------------------------------
{
  const id = createClientInstanceId()
  assert.equal(typeof id, 'string')
  assert.ok(id.length >= 8)
  assert.notEqual(id, createClientInstanceId())
  assert.equal(tableReviewRev({}), 0)
  assert.equal(tableReviewRev({ review_rev: 6 }), 6)
  const body = buildPatchBody({ title: 'X' }, { baseRev: 5, editSeq: 2, clientInstanceId: 'tab' })
  assert.deepEqual(body, { title: 'X', base_rev: 5, edit_seq: 2, client_instance_id: 'tab' })
}

// --- Continue entry carries merges + rev -----------------------------------
{
  const t = table({ cell_merges: [{ r: 1, c: 0, rs: 2, cs: 1 }], cell_merges_explicit: true })
  const entry = buildContinueTableEntry(t, 7)
  assert.equal(entry.review_rev, 7)
  assert.deepEqual(entry.cell_merges, t.cell_merges)
  assert.equal(entry.cell_merges_explicit, true)
  assert.deepEqual(entry.rows, t.rows)
  const legacy = buildContinueTableEntry({ table_id: 'x', rows: [], columns: [] }, 0)
  assert.equal('cell_merges' in legacy, false, 'no merges key when the table has none')
}

// --- rebaseTableEdit -----------------------------------------------------
{
  // Title vs cell: X changed the title, Y changed one cell.
  const base = table()
  const local = table({ title: 'X title' })
  const server = table({ rows: [['Metal products', '11'], ['Machinery &', '4'], ['Transport', '']] })
  const r = rebaseTableEdit(base, local, server)
  assert.equal(r.canMerge, true)
  assert.deepEqual(r.conflicts, [])
  assert.equal(r.table.title, 'X title')
  assert.equal(r.table.rows[0][1], '11')
  const d = describeRebase(base, local, server)
  assert.deepEqual(d.yours, ['title'])
  assert.deepEqual(d.kept, ['body'])
}
{
  // Different cells, same shape: both survive.
  const base = table()
  const local = table({ rows: [['Metal products', '10'], ['Machinery &', '5'], ['Transport', '']] })
  const server = table({ rows: [['Metal products', '12'], ['Machinery &', '4'], ['Transport', '']] })
  const r = rebaseTableEdit(base, local, server)
  assert.deepEqual(r.conflicts, [])
  assert.equal(r.table.rows[0][1], '12')
  assert.equal(r.table.rows[1][1], '5')
}
{
  // Same cell, different values → body conflict, nothing auto-resolved.
  const base = table()
  const local = table({ rows: [['Metal products', '1'], ['Machinery &', '4'], ['Transport', '']] })
  const server = table({ rows: [['Metal products', '2'], ['Machinery &', '4'], ['Transport', '']] })
  const r = rebaseTableEdit(base, local, server)
  assert.deepEqual(r.conflicts, ['body'])
  assert.equal(resolveRebaseConflicts(r, local, server, {}), null, 'unresolved until a choice is made')
  const pickedLocal = resolveRebaseConflicts(r, local, server, { body: 'local' })
  assert.equal(pickedLocal.rows[0][1], '1')
}
{
  // Y merged/deleted rows while X left the body untouched.
  const base = table()
  const local = table({ title: 'X title', columns: [{ name: 'Industry' }, { name: 'Units' }] })
  const joined = [['Metal products', '10'], ['Machinery & Transport', '4']]
  const server = table({ rows: joined })
  const r = rebaseTableEdit(base, local, server)
  assert.deepEqual(r.conflicts, [])
  assert.deepEqual(r.table.rows, joined, "Y's body wins whole")
  assert.equal(r.table.title, 'X title')
  assert.equal(r.table.columns[0].name, 'Industry')
}
{
  // Both changed the body with different shapes → one body conflict.
  const base = table()
  const local = table({ rows: [['Metal products', '10']] })
  const server = table({ rows: [['Metal products', '10'], ['Machinery & Transport', '4']] })
  const r = rebaseTableEdit(base, local, server)
  assert.deepEqual(r.conflicts, ['body'])
}
{
  // Column count changed on one side, body on the other → coupled conflict.
  const base = table()
  const local = table({
    columns: [{ name: 'Description' }, { name: 'Units' }, { name: 'Share' }],
    rows: [['Metal products', '10', ''], ['Machinery &', '4', ''], ['Transport', '', '']],
  })
  const server = table({ rows: [['Metal products', '99'], ['Machinery &', '4'], ['Transport', '']] })
  const r = rebaseTableEdit(base, local, server)
  assert.ok(r.conflicts.includes('columns') && r.conflicts.includes('body'))
  const resolved = resolveRebaseConflicts(r, local, server, { body: 'local' })
  assert.equal(resolved.columns.length, 3, 'coupled units take the same side')
  assert.equal(resolved.rows[0].length, 3)
}
{
  // Only local changes (server equals base) → result equals local.
  const base = table()
  const local = table({ title: 'Mine', rows: [['A', '1'], ['B', '2'], ['C', '3']] })
  const r = rebaseTableEdit(base, local, table())
  assert.deepEqual(r.conflicts, [])
  assert.deepEqual(overlayFromTable(r.table), overlayFromTable(local))
}
{
  // Local equals base → result equals server (empty edit never overwrites).
  const base = table()
  const server = table({ title: 'Theirs', rows: [['Z', '9'], ['Y', '8'], ['X', '7']] })
  const r = rebaseTableEdit(base, table(), server)
  assert.deepEqual(r.conflicts, [])
  assert.deepEqual(overlayFromTable(r.table), overlayFromTable(server))
}
{
  // cell_merges move with body; never mixed from different sides.
  const base = table()
  const localMerges = [{ r: 1, c: 0, rs: 2, cs: 1 }]
  const local = table({ cell_merges: localMerges, cell_merges_explicit: true })
  const server = table({ rows: [['Metal products', '11'], ['Machinery &', '4'], ['Transport', '']] })
  const r = rebaseTableEdit(base, local, server)
  assert.deepEqual(r.conflicts, ['body'], 'merges differ, so body is one conflict')
  const onlyLocal = rebaseTableEdit(base, local, table({ title: 'T' }))
  assert.deepEqual(onlyLocal.table.cell_merges, localMerges)
  assert.equal(onlyLocal.table.cell_merges_explicit, true)
}
{
  // No base available → Merge disabled.
  const r = rebaseTableEdit(null, table(), table())
  assert.equal(r.canMerge, false)
  assert.equal(r.table, null)
}

console.log('reviewTableSync.test.mjs: ok')
