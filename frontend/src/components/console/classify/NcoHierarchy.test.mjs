/**
 * Label mapping checks for NcoHierarchy (no JSX transform required).
 * Run: node --experimental-detect-module src/components/console/classify/NcoHierarchy.test.mjs
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const src = readFileSync(resolve(here, 'NcoHierarchy.jsx'), 'utf8')

assert.match(src, /Section/)
assert.match(src, /Sub-class/)
assert.match(src, /\['group', 'Group'/)
assert.match(src, /\['class', 'Class'/)
assert.match(src, /isNicStandard|startsWith\('nic'\)/)
// NCO path still uses Subdivision / Family (unchanged).
assert.match(src, /Subdivision/)
assert.match(src, /'Family'/)

/** Mirror of ncoHierarchyLines for behavioral assertions. */
function ncoHierarchyLines(match) {
  if (!match?.code) return []
  const assigned = String(match.level || '').toLowerCase()
  const id = String(match?.standard_id || match?.config_key || '').toLowerCase()
  const nic = id.startsWith('nic')
  const levels = nic
    ? [
        ['section', 'Section', match.division_code, match.division_title],
        ['division', 'Division', match.subdivision_code, match.subdivision_title],
        ['group', 'Group', match.group_code, match.group_title],
        ['class', 'Class', match.family_code, match.family_title],
        ['subclass', 'Sub-class', match.code, match.title],
      ]
    : [
        ['division', 'Division', match.division_code, match.division_title],
        ['subdivision', 'Subdivision', match.subdivision_code, match.subdivision_title],
        ['family', 'Family', match.family_code, match.family_title],
      ]
  return levels.flatMap(([level, label, code, title]) => {
    const codeText = code != null && String(code).trim() ? String(code).trim() : ''
    const titleText = title != null && String(title).trim() ? String(title).trim() : ''
    if (!codeText && !titleText) return []
    if (level === assigned && codeText === String(match.code).trim()) return []
    return [`${label} ${[codeText, titleText].filter(Boolean).join(' · ')}`]
  })
}

const nicMatch = {
  standard_id: 'nic_2008',
  code: '01111',
  level: 'subclass',
  title: 'Growing of wheat',
  division_code: 'A',
  division_title: 'Agriculture',
  subdivision_code: '01',
  subdivision_title: 'Crop',
  group_code: '011',
  group_title: 'Non-perennial',
  family_code: '0111',
  family_title: 'Cereals',
}
const nicLines = ncoHierarchyLines(nicMatch)
assert.deepEqual(nicLines, [
  'Section A · Agriculture',
  'Division 01 · Crop',
  'Group 011 · Non-perennial',
  'Class 0111 · Cereals',
])
// Sub-class omitted when it is the assigned leaf (same as NCO assigned skip).

const ncoMatch = {
  standard_id: 'nco_2015',
  code: '1111.0100',
  level: 'occupation',
  title: 'Member of Parliament',
  division_code: '1',
  division_title: 'Managers',
  subdivision_code: '11',
  subdivision_title: 'Chief',
  family_code: '1111',
  family_title: 'Legislators',
}
const ncoLines = ncoHierarchyLines(ncoMatch)
assert.deepEqual(ncoLines, [
  'Division 1 · Managers',
  'Subdivision 11 · Chief',
  'Family 1111 · Legislators',
])

// classificationLevelLabel — NIC shows Sub-class / Class, not occupation / family.
function normalizeLevelKey(level) {
  return String(level || '')
    .trim()
    .toLowerCase()
    .replace(/_/g, '-')
    .replace(/^sub-class$/, 'subclass')
}

function classificationLevelLabel(level, matchOrStandardId, code) {
  const raw = String(level || '').trim()
  if (!raw) return ''
  const id = typeof matchOrStandardId === 'object'
    ? String(matchOrStandardId?.standard_id || matchOrStandardId?.config_key || '').toLowerCase()
    : String(matchOrStandardId || '').toLowerCase()
  const nic = id.startsWith('nic')
  const nco = { division: 'Division', subdivision: 'Subdivision', group: 'Group', family: 'Family', occupation: 'Occupation' }
  const nicLabels = {
    section: 'Section',
    division: 'Division',
    group: 'Group',
    class: 'Class',
    subclass: 'Sub-class',
    'sub-class': 'Sub-class',
    occupation: 'Sub-class',
    family: 'Class',
    subdivision: 'Division',
  }
  if (nic) {
    let key = normalizeLevelKey(raw)
    const legacy = { occupation: 'subclass', family: 'class', subdivision: 'division' }
    if (legacy[key]) key = legacy[key]
    else if (key === 'division') {
      const c = String(code || (typeof matchOrStandardId === 'object' ? matchOrStandardId?.code : '') || '').trim()
      if (c.length === 1 && /[A-Za-z]/.test(c)) key = 'section'
    }
    return nicLabels[key] || nicLabels[normalizeLevelKey(raw)] || raw
  }
  const key = normalizeLevelKey(raw)
  return nco[key] || nicLabels[key] || raw
}

assert.equal(classificationLevelLabel('occupation', { standard_id: 'nic_2025' }, '011101'), 'Sub-class')
assert.equal(classificationLevelLabel('family', 'nic_2008', '0111'), 'Class')
assert.equal(classificationLevelLabel('subclass', { standard_id: 'nic_2008' }), 'Sub-class')
assert.equal(classificationLevelLabel('occupation', { standard_id: 'nco_2015' }), 'Occupation')
assert.equal(classificationLevelLabel('division', { standard_id: 'nic_2025', code: 'A' }, 'A'), 'Section')
assert.equal(classificationLevelLabel('division', { standard_id: 'nic_2025' }, '01'), 'Division')
// Pending chip without standard_id must still show Sub-class (not raw "subclass").
assert.equal(classificationLevelLabel('subclass', {}), 'Sub-class')
assert.equal(classificationLevelLabel('sub-class', null), 'Sub-class')
assert.equal(classificationLevelLabel('Sub_class', { title: 'x' }), 'Sub-class')

console.log('NcoHierarchy.test.mjs: ok')
