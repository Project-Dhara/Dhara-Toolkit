/**
 * Normalize FastAPI `detail` / job `error` into a single client-facing string.
 * Prefer intended messages; never invent stack traces here.
 */
export function formatApiErrorDetail(detail, fallback = 'Request failed') {
  if (detail == null || detail === '') return fallback
  if (typeof detail === 'string') {
    const s = detail.trim()
    return s || fallback
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === 'string') return item.trim()
        if (item && typeof item === 'object') {
          const msg = item.msg || item.message || item.detail
          if (typeof msg === 'string' && msg.trim()) return msg.trim()
        }
        return ''
      })
      .filter(Boolean)
    return parts.length ? parts.join('; ') : fallback
  }
  if (typeof detail === 'object') {
    const msg = detail.msg || detail.message || detail.detail
    if (typeof msg === 'string' && msg.trim()) return msg.trim()
  }
  return fallback
}

/** Fallback that names the selected classification standard. */
export function classificationMatchFallback(standardName) {
  const name = String(standardName || '').trim() || 'classification'
  return `${name} matching failed`
}
