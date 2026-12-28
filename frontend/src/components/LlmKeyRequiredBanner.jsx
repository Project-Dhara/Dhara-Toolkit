'use client'

import { useState } from 'react'
import Button from './ui/Button'
import LlmSetupDialog from './llm/LlmSetupDialog'

/**
 * Shown at the start of Console / PDF upload when AI assistance (cloud key or
 * local model) is not set up. Uploads still work; AI-assisted steps are skipped.
 * "Set up AI assistance" opens the same chooser as Settings, in place.
 */
export default function LlmKeyRequiredBanner({ onGoSettings }) {
  const [setupOpen, setSetupOpen] = useState(false)
  return (
    <div className="rounded-lg border border-[#f3c98b] bg-[#fffaf1] px-4 py-3.5 text-sm leading-relaxed text-[#8a5a12]">
      <strong>AI assistance is not set up (optional)</strong>
      <div className="mt-1">
        Uploads work without it, but metadata auto-fill and AI suggestions will not run.
        Add an OpenAI key or use the local model — here, or later in Settings → AI assistance.
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2.5">
        <Button type="button" onClick={() => setSetupOpen(true)}>
          Set up AI assistance
        </Button>
        {onGoSettings && (
          <Button type="button" variant="secondary" onClick={onGoSettings}>
            Open Settings
          </Button>
        )}
      </div>
      <LlmSetupDialog
        open={setupOpen}
        onClose={() => setSetupOpen(false)}
        onConfigured={() => setSetupOpen(false)}
      />
    </div>
  )
}
