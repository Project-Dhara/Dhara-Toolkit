'use client'

import { useEffect, useState } from 'react'
import Button from '../ui/Button'
import { useApp } from '../../context/AppContext'
import LocalModelSteps, { LOCAL_MODEL_FALLBACK } from './LocalModelSteps'

// One place to choose how AI assistance runs: a cloud key, a local model, or
// off. Used in Settings and in the "Set up AI auto-fill" dialog on the
// metadata step, so both paths behave the same. Every action saves straight
// away — there is no separate Save step to miss.
//
// What gets stored is unchanged: provider ("openai" | "self-hosted" | none),
// api key, base URL and model, via AppContext.onSaveKey (POST /api/llm-key).

const MODES = [
  {
    value: 'cloud',
    label: 'Cloud (OpenAI)',
    hint: 'Best results. Uses your OpenAI API key; requests go to OpenAI.',
  },
  {
    value: 'local',
    label: 'Local model',
    hint: 'Runs on your own machine or server. Private and free, but slower.',
    desktopHint: 'Runs Gemma 3 1B on this computer. Private and free, but slower (~800 MB download).',
  },
  {
    value: 'off',
    label: 'Off',
    hint: 'No AI assistance. You fill metadata by hand.',
  },
]

function modeForProvider(provider) {
  const p = String(provider || '').trim()
  if (p === 'self-hosted') return 'local'
  if (p) return 'cloud'
  return null
}

const inputClass =
  'h-10 w-full rounded-xl border border-line-strong bg-surface px-3 font-body text-[14.5px] text-ink transition-all duration-dhara ease-dhara outline-none focus:border-teal focus:shadow-focus-ring placeholder:text-ink-soft/60'
const labelClass = 'text-[13px] font-medium text-ink'
const TONE_CLASS = {
  ok: 'text-[13px] text-green',
  warn: 'text-[13px] text-yellow',
  error: 'text-[13px] text-coral',
  none: 'text-[13px] text-ink-muted',
}

export default function LlmSetupPanel({ onConfigured, framed = true }) {
  const { settings, keySaved, llmCryptoError, onSaveKey } = useApp()
  const savedProvider = keySaved ? String(settings.provider || '').trim() : ''
  const savedMode = modeForProvider(savedProvider)

  const [isDesktop, setIsDesktop] = useState(false)
  const [mode, setMode] = useState(() => savedMode)
  const [apiKey, setApiKey] = useState(() => (savedProvider && savedProvider !== 'self-hosted' ? settings.apiKey || '' : ''))
  const [baseUrl, setBaseUrl] = useState(() => (savedProvider === 'self-hosted' ? settings.baseUrl || '' : ''))
  const [model, setModel] = useState(() => (savedProvider === 'self-hosted' ? settings.model || '' : ''))
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [confirmOff, setConfirmOff] = useState(false)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState(null) // { tone, text }

  useEffect(() => {
    setIsDesktop(Boolean(window.dharaDesktop?.isDesktop))
  }, [])

  // AppContext loads the saved credential asynchronously after login and
  // reloads it after every save: follow it so the form shows what is stored.
  useEffect(() => {
    if (savedMode) setMode(savedMode)
    if (savedProvider === 'self-hosted') {
      setBaseUrl(settings.baseUrl || '')
      setModel(settings.model || '')
      setApiKey('')
    } else if (savedProvider) {
      setApiKey(settings.apiKey || '')
      setBaseUrl('')
      setModel('')
    }
  }, [savedMode, savedProvider, settings.apiKey, settings.baseUrl, settings.model])

  // A custom (non-Gemma) local setup lives under "Advanced": open it when that is what's saved.
  useEffect(() => {
    if (savedProvider !== 'self-hosted') return
    const usesDefault = (settings.model || '') === LOCAL_MODEL_FALLBACK.modelId
      && (settings.baseUrl || '') === LOCAL_MODEL_FALLBACK.baseUrl
    if (!usesDefault) setShowAdvanced(true)
  }, [savedProvider, settings.model, settings.baseUrl])

  const save = async (next, successText) => {
    setSaving(true)
    setMessage(null)
    try {
      const ok = await onSaveKey(next)
      if (ok) {
        if (successText) setMessage({ tone: 'ok', text: successText })
        onConfigured?.(next)
      } else {
        setMessage({ tone: 'error', text: 'Could not save. Check the details and try again.' })
      }
      return ok
    } finally {
      setSaving(false)
    }
  }

  const chooseMode = (value) => {
    setMode(value)
    setMessage(null)
    setConfirmOff(false)
  }

  const savedCloudKey = savedProvider && savedProvider !== 'self-hosted' ? settings.apiKey || '' : ''
  const cloudDirty = apiKey.trim() !== savedCloudKey.trim()
  const canSaveCloud = Boolean(apiKey.trim()) && (cloudDirty || savedMode !== 'cloud')

  const savedLocalBase = savedProvider === 'self-hosted' ? settings.baseUrl || '' : ''
  const savedLocalModel = savedProvider === 'self-hosted' ? settings.model || '' : ''
  const customDirty = baseUrl.trim() !== savedLocalBase.trim() || model.trim() !== savedLocalModel.trim()
  const canSaveCustom = Boolean(baseUrl.trim() && model.trim()) && (customDirty || savedMode !== 'local')

  const status = llmCryptoError
    ? { tone: 'warn', text: 'The saved key could not be read — enter it again.' }
    : savedMode === 'cloud'
      ? { tone: 'ok', text: 'Using OpenAI' }
      : savedMode === 'local'
        ? { tone: 'ok', text: `Using local model${settings.model ? ` ${settings.model}` : ''}` }
        : { tone: 'none', text: 'AI assistance is off' }

  const customServerFields = (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-1.5">
          <label className={labelClass} htmlFor="dhara-llm-base-url">Server URL</label>
          <input
            id="dhara-llm-base-url"
            className={inputClass}
            type="text"
            placeholder={LOCAL_MODEL_FALLBACK.baseUrl}
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
          <div className="text-[12px] text-ink-muted">Any OpenAI-compatible endpoint, e.g. Ollama.</div>
        </div>
        <div className="flex min-w-0 flex-col gap-1.5">
          <label className={labelClass} htmlFor="dhara-llm-model">Model</label>
          <input
            id="dhara-llm-model"
            className={inputClass}
            type="text"
            placeholder={LOCAL_MODEL_FALLBACK.modelId}
            value={model}
            onChange={(e) => setModel(e.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
          <div className="text-[12px] text-ink-muted">Small CPU models (e.g. gemma3:1b) suit 8 GB RAM machines.</div>
        </div>
      </div>
      <div>
        <Button
          disabled={!canSaveCustom}
          loading={saving}
          onClick={() => {
            void save(
              { provider: 'self-hosted', apiKey: '', baseUrl: baseUrl.trim(), model: model.trim() },
              `Saved. AI assistance will use ${model.trim()}.`,
            )
          }}
        >
          Use this server
        </Button>
      </div>
    </div>
  )

  const body = (
    <div className="flex flex-col gap-[18px]">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex max-w-[640px] flex-col gap-1">
          <div className="text-[16px] font-semibold tracking-tight text-ink">AI assistance</div>
          <div className="text-sm text-ink-soft">
            Powers metadata auto-fill, NCO matching suggestions and other AI assists. Choose how it runs.
          </div>
        </div>
        <span className={TONE_CLASS[status.tone]} role="status">{status.text}</span>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3" role="radiogroup" aria-label="How AI assistance runs">
        {MODES.map((m) => {
          const active = mode === m.value
          return (
            <button
              key={m.value}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => chooseMode(m.value)}
              className={`flex flex-col gap-1 rounded-xl border px-4 py-3 text-left transition-colors ${
                active
                  ? 'border-teal bg-sage/70 shadow-sm'
                  : 'border-line bg-surface hover:border-teal/40 hover:bg-sage/30'
              }`}
            >
              <span className="flex items-center gap-2 text-[14px] font-semibold text-ink">
                <span
                  aria-hidden="true"
                  className={`h-3.5 w-3.5 flex-none rounded-full border ${active ? 'border-[4px] border-teal' : 'border-line-strong'}`}
                />
                {m.label}
                {savedMode === m.value ? (
                  <span className="ml-auto text-[11px] font-medium text-green">In use</span>
                ) : null}
              </span>
              <span className="text-[12.5px] leading-snug text-ink-soft">
                {isDesktop && m.desktopHint ? m.desktopHint : m.hint}
              </span>
            </button>
          )
        })}
      </div>

      {mode === 'cloud' ? (
        <div className="flex flex-col gap-3">
          <div className="flex max-w-[520px] flex-col gap-1.5">
            <label className={labelClass} htmlFor="dhara-llm-api-key">OpenAI API key</label>
            <input
              id="dhara-llm-api-key"
              name="dhara-llm-api-key"
              className={inputClass}
              type="password"
              placeholder="sk-…"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              autoComplete="new-password"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              data-1p-ignore="true"
              data-lpignore="true"
              data-form-type="other"
            />
            <div className="text-[12px] text-ink-muted">Stored encrypted on the server; never kept in the browser.</div>
          </div>
          <div>
            <Button
              disabled={!canSaveCloud}
              loading={saving}
              onClick={() => {
                void save(
                  { provider: 'openai', apiKey: apiKey.trim(), baseUrl: '', model: '' },
                  'Saved. AI assistance will use OpenAI.',
                )
              }}
            >
              Save key
            </Button>
          </div>
        </div>
      ) : null}

      {mode === 'local' ? (
        isDesktop ? (
          <div className="flex flex-col gap-4">
            <LocalModelSteps
              saving={saving}
              inUseModel={savedMode === 'local'
                && (settings.baseUrl || '') === LOCAL_MODEL_FALLBACK.baseUrl ? settings.model || '' : ''}
              onUse={({ baseUrl: url, model: modelId }) => {
                void save(
                  { provider: 'self-hosted', apiKey: '', baseUrl: url, model: modelId },
                  `Saved. AI assistance will use ${modelId} on this computer.`,
                )
              }}
            />
            <div className="border-t border-line pt-3">
              <button
                type="button"
                className="text-[13px] font-semibold text-teal hover:underline"
                aria-expanded={showAdvanced}
                onClick={() => setShowAdvanced((v) => !v)}
              >
                {showAdvanced ? 'Hide advanced' : 'Advanced: use a different server or model'}
              </button>
              {showAdvanced ? <div className="mt-3">{customServerFields}</div> : null}
            </div>
          </div>
        ) : (
          customServerFields
        )
      ) : null}

      {mode === 'off' ? (
        <div className="flex flex-col gap-3 text-[13px] text-ink-soft">
          {keySaved ? (
            confirmOff ? (
              <>
                <div>This removes the saved AI settings. Auto-fill and AI suggestions stop until you set them up again.</div>
                <div className="flex flex-wrap gap-3">
                  <Button
                    loading={saving}
                    className="!bg-[#c45c4a] hover:!bg-[#a84a3b]"
                    onClick={() => {
                      void save(
                        { provider: '', apiKey: '', baseUrl: '', model: '' },
                        null, // the status line and the Off panel already say so
                      ).then(() => setConfirmOff(false))
                    }}
                  >
                    Turn off and remove
                  </Button>
                  <Button variant="secondary" onClick={() => setConfirmOff(false)}>Keep current setup</Button>
                </div>
              </>
            ) : (
              <div>
                <Button variant="secondary" onClick={() => setConfirmOff(true)}>Turn off AI assistance</Button>
              </div>
            )
          ) : (
            <div>AI assistance is off. Uploads still work; you fill metadata by hand.</div>
          )}
        </div>
      ) : null}

      {!mode ? (
        <div className="text-[13px] text-ink-soft">Pick an option above to set up AI assistance.</div>
      ) : null}

      {message ? <div className={TONE_CLASS[message.tone]} role="status">{message.text}</div> : null}
    </div>
  )

  if (!framed) return body
  return (
    <div className="flex flex-col gap-[18px] rounded-2xl border border-line/90 bg-surface p-6">
      {body}
    </div>
  )
}
