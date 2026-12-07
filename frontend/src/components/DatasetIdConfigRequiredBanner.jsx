'use client'

import Button from './ui/Button'

/**
 * Shown at Console / PDF upload when Dataset ID configuration is incomplete.
 * Opens Settings on the Dataset ID tab so the steward can set prefix, separator,
 * and statistics before uploading.
 */
export default function DatasetIdConfigRequiredBanner({ onGoSettings }) {
  return (
    <div className="rounded-lg border border-coral/70 bg-[rgba(217,91,104,0.12)] px-4 py-3.5 text-sm leading-relaxed text-ink">
      <strong className="text-coral">Dataset ID not configured</strong>
      <div className="mt-1 text-[#7a2e36]">
        Set prefix, separator, and data category in Settings before uploading.
        New dataset IDs use these values at extraction.
      </div>
      {onGoSettings && (
        <div className="mt-3">
          <Button type="button" onClick={onGoSettings}>
            Open Dataset ID settings
          </Button>
        </div>
      )}
    </div>
  )
}
