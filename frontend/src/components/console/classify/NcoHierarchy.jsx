/** Parent levels for an NCO / NIC suggestion. Empty when the match has no code. */

function isNicStandard(matchOrId) {
  if (matchOrId && typeof matchOrId === 'object') {
    const id = String(matchOrId.standard_id || matchOrId.config_key || '').toLowerCase()
    return id.startsWith('nic')
  }
  return String(matchOrId || '').toLowerCase().startsWith('nic')
}

/** Normalize level tokens: Sub-class / sub_class / SUBCLASS → subclass. */
export function normalizeLevelKey(level) {
  return String(level || '')
    .trim()
    .toLowerCase()
    .replace(/_/g, '-')
    .replace(/^sub-class$/, 'subclass')
}

/** Map pipeline/storage slot names → NIC canonical level keys. */
export function canonicalNicLevel(level, code) {
  const lv = normalizeLevelKey(level)
  if (!lv) return lv
  const legacy = {
    occupation: 'subclass',
    family: 'class',
    subdivision: 'division',
  }
  if (legacy[lv]) return legacy[lv]
  // Unremapped pipeline "division" is NIC section (1 letter); remapped "division" is 2 digits.
  if (lv === 'division') {
    const c = String(code || '').trim()
    if (c.length === 1 && /[A-Za-z]/.test(c)) return 'section'
  }
  return lv
}

const NIC_LEVEL_LABELS = {
  section: 'Section',
  division: 'Division',
  group: 'Group',
  class: 'Class',
  subclass: 'Sub-class',
  // Hyphen / underscore variants (defensive).
  'sub-class': 'Sub-class',
  // Legacy pipeline names (defensive if an older payload slips through).
  occupation: 'Sub-class',
  family: 'Class',
  subdivision: 'Division',
}

const NCO_LEVEL_LABELS = {
  division: 'Division',
  subdivision: 'Subdivision',
  group: 'Group',
  family: 'Family',
  occupation: 'Occupation',
}

/** Human-readable level label for Suggest / Harmonise UI. */
export function classificationLevelLabel(level, matchOrStandardId, code) {
  const raw = String(level || '').trim()
  if (!raw) return ''
  const nic = isNicStandard(matchOrStandardId)
  if (nic) {
    const key = canonicalNicLevel(
      raw,
      code ?? (typeof matchOrStandardId === 'object' ? matchOrStandardId?.code : undefined),
    )
    return NIC_LEVEL_LABELS[key] || NIC_LEVEL_LABELS[normalizeLevelKey(raw)] || raw
  }
  const key = normalizeLevelKey(raw)
  // Prefer NCO labels; fall back to shared/NIC display names so pending chips
  // without standard_id still show "Sub-class" instead of raw "subclass".
  return NCO_LEVEL_LABELS[key] || NIC_LEVEL_LABELS[key] || raw
}

export function ncoHierarchyLines(match) {
  if (!match?.code) return []
  const nic = isNicStandard(match)
  const assigned = nic
    ? canonicalNicLevel(match.level, match.code)
    : String(match.level || '').toLowerCase()
  // Storage slots: division_*=section, subdivision_*=division, family_*=class for NIC.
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

export default function NcoHierarchy({ match, className = 'text-ink-soft' }) {
  const lines = ncoHierarchyLines(match)
  if (!lines.length) return null
  return (
    <div className={`mt-1 space-y-0.5 text-[11px] leading-snug ${className}`}>
      {lines.map((line) => (
        <div key={line}>{line}</div>
      ))}
    </div>
  )
}
