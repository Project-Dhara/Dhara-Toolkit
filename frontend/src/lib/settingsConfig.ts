import { getStoredUser } from './auth'
import { getNmdsMandatoryConcepts, NMDS_TOPICS } from './nmdsConcepts'
import { SDG_CONCEPT_TEMPLATE } from './sdgConcepts'

const DATASET_ID_KEY = 'dhara.datasetIdConfig'
const METADATA_REQUIRED_KEY = 'dhara.metadataRequiredFields'
const METADATA_STANDARD_KEY = 'dhara.metadataStandard'
const NMDS_REQUIRED_SECTIONS_KEY = 'dhara.nmdsRequiredSections'
const NMDS_REQUIRED_FIELDS_KEY = 'dhara.nmdsRequiredFields'
const SDG_REQUIRED_FIELDS_KEY = 'dhara.sdgRequiredFields'
const CUSTOM_DATA_CATEGORIES_KEY = 'dhara.customDataCategories'

/** Statistics domains for Dataset ID stems (annexure Demographic/Social + Economic). */
export const STATISTICS_OPTIONS = [
  'Vital Statistics',
  'Labour Statistics',
  'Education Statistics',
  'Health Statistics',
  'Transport Statistics',
  'Economic Accounts',
  'Industrial Statistics',
  'Mining, Manufacturing, Construction',
]

export const METADATA_STANDARD_OPTIONS = [
  { value: 'nmds', label: 'Metadata(NMDS)' },
  { value: 'sdg', label: 'Metadata(Sustainable Development Goals)' },
] as const

export type MetadataStandard = (typeof METADATA_STANDARD_OPTIONS)[number]['value']

export const DEFAULT_METADATA_STANDARD: MetadataStandard = 'nmds'

/** Dataset ID parts are always joined with this; not steward-editable. */
export const DATASET_ID_SEPARATOR = '_'

export const DEFAULT_DATASET_ID_CONFIG = {
  // Empty until the steward sets catalogue stem and statistics domain.
  prefix: '',
  separator: DATASET_ID_SEPARATOR,
  statistics: '',
}

export const DEFAULT_METADATA_REQUIRED_FIELDS = {
  product: true,
  description: true,
  owner: true,
  autoTagDomain: false,
}

/** NMDS section item_nos that must be filled before catalogue push (all by default). */
export const DEFAULT_NMDS_REQUIRED_SECTIONS: Record<string, boolean> = {
  '1': true,
  '2': true,
  '3': true,
  '4': true,
  '5': true,
  '6': true,
  '7': true,
  '8': true,
  '9': true,
}

/** Every NMDS concept field required by default (legacy behaviour). */
export function buildDefaultNmdsRequiredFields(): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  for (const topic of NMDS_TOPICS) {
    for (const item of topic.items || []) {
      if (item?.concept) out[item.concept] = true
    }
  }
  return out
}

/** NMDS 2.0 mandatory concepts always stay required, including stored prefs. */
export function withMandatoryNmdsRequiredFields(
  fields: Record<string, boolean> | null | undefined,
): Record<string, boolean> {
  const next = { ...(fields && typeof fields === 'object' ? fields : {}) }
  for (const concept of getNmdsMandatoryConcepts()) {
    next[concept] = true
  }
  return next
}

export const DEFAULT_NMDS_REQUIRED_FIELDS = buildDefaultNmdsRequiredFields()

function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : fallback
  } catch {
    return fallback
  }
}

function writeJson(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // ignore (e.g. localStorage disabled)
  }
}

/** Dataset ID config is per account, so a new user on this browser starts empty. */
function datasetIdKey() {
  const email = String(getStoredUser()?.email || '').trim().toLowerCase()
  return email ? `${DATASET_ID_KEY}:${email}` : DATASET_ID_KEY
}

export function getDatasetIdConfig() {
  return {
    ...DEFAULT_DATASET_ID_CONFIG,
    ...readJson(datasetIdKey(), {}),
    separator: DATASET_ID_SEPARATOR,
  }
}

export function setDatasetIdConfig(config: unknown) {
  writeJson(datasetIdKey(), config)
}

/** True when prefix, separator, and statistics are all set (required before upload). */
export function isDatasetIdConfigComplete(config?: { prefix?: string; separator?: string; statistics?: string }) {
  const cfg = config || getDatasetIdConfig()
  return Boolean(
    String(cfg.prefix || '').trim()
    && String(cfg.separator || '').trim()
    && String(cfg.statistics || '').trim(),
  )
}

/** Short form used in generated table / dataset IDs (Vital Statistics → VS). */
export function statisticsShortForm(statistics?: string) {
  const label = String(statistics || '').trim()
  if (!label) return 'VS' // illustrative / backend fallback when unset
  const known: Record<string, string> = {
    'Vital Statistics': 'VS',
    'Labour Statistics': 'LS',
    'Education Statistics': 'ES',
    'Health Statistics': 'HS',
    'Transport Statistics': 'TS',
    'Economic Accounts': 'EA',
    'Industrial Statistics': 'IS',
    'Mining, Manufacturing, Construction': 'MMC',
  }
  if (known[label]) return known[label]
  const initials = label.match(/[A-Za-z0-9]+/g)?.map((w) => w[0]?.toUpperCase() || '').join('') || 'STAT'
  return initials.slice(0, 6)
}

/** Steward-typed Data Category values, offered alongside the built-in list. */
export function getCustomDataCategories(): string[] {
  try {
    const raw = localStorage.getItem(CUSTOM_DATA_CATEGORIES_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.filter((v) => typeof v === 'string' && v.trim()) : []
  } catch {
    return []
  }
}

export function addCustomDataCategory(value?: string) {
  const label = String(value || '').trim()
  if (!label) return
  const lower = label.toLowerCase()
  if (STATISTICS_OPTIONS.some((opt) => opt.toLowerCase() === lower)) return
  const existing = getCustomDataCategories()
  if (existing.some((opt) => opt.toLowerCase() === lower)) return
  writeJson(CUSTOM_DATA_CATEGORIES_KEY, [...existing, label])
}

/** Payload for upload APIs so the backend stamps the same ID shape as Settings. */
export function datasetIdConfigPayload() {
  const cfg = getDatasetIdConfig()
  return {
    prefix: cfg.prefix,
    separator: cfg.separator,
    statistics: cfg.statistics,
  }
}

export function getMetadataRequiredFields() {
  const stored = readJson<typeof DEFAULT_METADATA_REQUIRED_FIELDS | null>(METADATA_REQUIRED_KEY, null)
  if (!stored) return { ...DEFAULT_METADATA_REQUIRED_FIELDS }
  return stored
}

export function setMetadataRequiredFields(fields: unknown) {
  writeJson(METADATA_REQUIRED_KEY, fields)
}

function isMetadataStandard(value: unknown): value is MetadataStandard {
  return METADATA_STANDARD_OPTIONS.some((opt) => opt.value === value)
}

export function getMetadataStandard(): MetadataStandard {
  try {
    const raw = localStorage.getItem(METADATA_STANDARD_KEY)
    if (!raw) return DEFAULT_METADATA_STANDARD
    const parsed = JSON.parse(raw)
    return isMetadataStandard(parsed) ? parsed : DEFAULT_METADATA_STANDARD
  } catch {
    return DEFAULT_METADATA_STANDARD
  }
}

export function setMetadataStandard(standard: MetadataStandard) {
  writeJson(METADATA_STANDARD_KEY, standard)
}

export function getNmdsRequiredSections(): Record<string, boolean> {
  const stored = readJson<Record<string, boolean> | null>(NMDS_REQUIRED_SECTIONS_KEY, null)
  if (!stored) return { ...DEFAULT_NMDS_REQUIRED_SECTIONS }
  return { ...DEFAULT_NMDS_REQUIRED_SECTIONS, ...stored }
}

export function setNmdsRequiredSections(sections: unknown) {
  writeJson(NMDS_REQUIRED_SECTIONS_KEY, sections)
}

/** Section item_nos currently marked required (derived from field toggles when present). */
export function getNmdsRequiredSectionNos(): string[] {
  const fields = getNmdsRequiredFields()
  return NMDS_TOPICS
    .filter((topic) => (topic.items || []).some((item) => Boolean(fields[item.concept])))
    .map((topic) => String(topic.item_no))
}

/**
 * Per-concept required map. Migrates older section-only settings when field
 * preferences have not been saved yet.
 */
export function getNmdsRequiredFields(): Record<string, boolean> {
  const stored = readJson<Record<string, boolean> | null>(NMDS_REQUIRED_FIELDS_KEY, null)
  if (stored && typeof stored === 'object') {
    return withMandatoryNmdsRequiredFields({ ...DEFAULT_NMDS_REQUIRED_FIELDS, ...stored })
  }
  const sections = getNmdsRequiredSections()
  const out: Record<string, boolean> = {}
  for (const topic of NMDS_TOPICS) {
    const sectionOn = sections[topic.item_no] !== false
    for (const item of topic.items || []) {
      if (item?.concept) out[item.concept] = sectionOn
    }
  }
  return withMandatoryNmdsRequiredFields(out)
}

export function setNmdsRequiredFields(fields: unknown) {
  const normalized = withMandatoryNmdsRequiredFields(
    fields && typeof fields === 'object' ? (fields as Record<string, boolean>) : {},
  )
  writeJson(NMDS_REQUIRED_FIELDS_KEY, normalized)
  // Keep section summary in sync for older readers / workspace clear.
  const sections: Record<string, boolean> = {}
  for (const topic of NMDS_TOPICS) {
    sections[topic.item_no] = (topic.items || []).some((item) => Boolean(normalized[item.concept]))
  }
  writeJson(NMDS_REQUIRED_SECTIONS_KEY, sections)
}

/** Concept names currently marked required (for NMDS completeness checks). */
export function getNmdsRequiredConcepts(): string[] {
  const map = getNmdsRequiredFields()
  return Object.keys(map).filter((key) => Boolean(map[key]))
}

/** Every SDG indicator field required by default (legacy behaviour). */
export function buildDefaultSdgRequiredFields(): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  for (const row of SDG_CONCEPT_TEMPLATE) {
    if (!row.section && row.concept) out[row.concept] = true
  }
  return out
}

export const DEFAULT_SDG_REQUIRED_FIELDS = buildDefaultSdgRequiredFields()

export function getSdgRequiredFields(): Record<string, boolean> {
  const stored = readJson<Record<string, boolean> | null>(SDG_REQUIRED_FIELDS_KEY, null)
  if (stored && typeof stored === 'object') {
    return { ...DEFAULT_SDG_REQUIRED_FIELDS, ...stored }
  }
  return { ...DEFAULT_SDG_REQUIRED_FIELDS }
}

export function setSdgRequiredFields(fields: unknown) {
  writeJson(SDG_REQUIRED_FIELDS_KEY, fields)
}

export function getSdgRequiredConcepts(): string[] {
  const map = getSdgRequiredFields()
  return Object.keys(map).filter((key) => Boolean(map[key]))
}
