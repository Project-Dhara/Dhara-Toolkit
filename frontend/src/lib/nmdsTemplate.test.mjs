/**
 * Run: node --test src/lib/nmdsTemplate.test.mjs  (from frontend/)
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'

const { NMDS_CONCEPT_TEMPLATE, NMDS_TEMPLATE_HEADERS, nmdsTemplateRows } = await import('./nmdsConcepts.js')

test('blank NMDS template lists every concept, with empty details', () => {
  const [header, ...rows] = nmdsTemplateRows()
  assert.deepEqual(header, NMDS_TEMPLATE_HEADERS)
  assert.deepEqual(rows.map((r) => r[1]), NMDS_CONCEPT_TEMPLATE.map((r) => r.concept))
  assert.ok(rows.every((r) => r[2] === ''))
})

test('Required follows settings, and NMDS 2.0 mandatory items are always Yes', () => {
  const rows = nmdsTemplateRows({ 'Sampling error': true, 'Contact Organisation': false })
  const required = (concept) => rows.find((r) => r[1] === concept)[3]
  assert.equal(required('Sampling error'), 'Yes') // optional, turned on in settings
  assert.equal(required('Contact Organisation'), 'Yes') // 1.1 is mandatory
  assert.equal(required('Coherence'), 'No')
  assert.equal(required('Contact'), '') // section header
})

test('filled download carries the entered details', () => {
  const rows = nmdsTemplateRows({}, { 'Data description': 'Annual SDP estimates' })
  assert.equal(rows.find((r) => r[1] === 'Data description')[2], 'Annual SDP estimates')
  assert.equal(rows.find((r) => r[1] === 'Coherence')[2], '')
})
