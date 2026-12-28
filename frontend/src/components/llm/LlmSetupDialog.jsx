'use client'

import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import Button from '../ui/Button'
import LlmSetupPanel from './LlmSetupPanel'

/**
 * Opened where AI auto-fill needs a model but none is set up, so the steward
 * can pick a cloud key or the local model without leaving their work. Closes
 * itself once a cloud key or local model is saved; the caller retries.
 */
export default function LlmSetupDialog({ open, onClose, onConfigured }) {
  const [mounted, setMounted] = useState(false)
  useEffect(() => { setMounted(true) }, [])

  if (!open || !mounted) return null

  return createPortal(
    <div
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-[rgba(16,64,63,0.52)] p-5"
      role="dialog"
      aria-modal="true"
      aria-labelledby="llm-setup-title"
      onClick={onClose}
    >
      <div
        className="relative flex max-h-[90vh] w-full max-w-[760px] flex-col gap-4 overflow-y-auto rounded-xl border border-line bg-white p-6 shadow-[0_16px_40px_rgba(16,64,63,0.18)]"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          className="absolute right-4 top-4 flex h-8 w-8 items-center justify-center rounded-md text-ink-soft hover:bg-mist hover:text-ink"
          onClick={onClose}
          aria-label="Close"
        >
          <X size={18} />
        </button>
        <div className="flex flex-col gap-1 pr-10">
          <div id="llm-setup-title" className="text-[18px] font-bold text-ink">Set up AI auto-fill</div>
          <div className="text-[13px] text-ink-soft">
            Choose a cloud key or a local model. Auto-fill runs as soon as it is saved. You can change
            this later in Settings.
          </div>
        </div>
        <LlmSetupPanel
          framed={false}
          onConfigured={(next) => {
            if (String(next?.provider || '').trim()) onConfigured?.(next)
          }}
        />
        <div className="flex justify-end">
          <Button variant="secondary" size="sm" onClick={onClose}>Fill by hand instead</Button>
        </div>
      </div>
    </div>,
    document.body,
  )
}
