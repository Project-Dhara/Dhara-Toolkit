'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import Button from '../ui/Button'
import GemmaTermsDialog from '../GemmaTermsDialog'

export const LOCAL_MODEL_FALLBACK = {
  modelId: 'gemma3:1b',
  baseUrl: 'http://127.0.0.1:11434/v1',
  approxSizeLabel: '~800 MB',
}

const OLLAMA_IPC_TIMEOUT_MS = 20000

function withTimeout(promise, ms, label) {
  return Promise.race([
    promise,
    new Promise((_, reject) => {
      setTimeout(() => reject(new Error(`${label} timed out after ${Math.round(ms / 1000)}s`)), ms)
    }),
  ])
}

/**
 * Desktop-only guided steps for Gemma 3 1B via bundled (or system) Ollama:
 * start Ollama → download the model → use it. "Use" saves the local model as
 * the LLM straight away (no separate Save), via `onUse({ baseUrl, model })`.
 */
export default function LocalModelSteps({ onUse, inUseModel = '', saving = false }) {
  const [status, setStatus] = useState(null)
  const [checking, setChecking] = useState(true)
  const [starting, setStarting] = useState(false)
  const [pull, setPull] = useState(null)
  const [confirmPull, setConfirmPull] = useState(false)
  const [testNote, setTestNote] = useState('')
  const [testing, setTesting] = useState(false)
  const [termsStatus, setTermsStatus] = useState(null)
  const [termsDialogOpen, setTermsDialogOpen] = useState(false)
  const pendingPullAfterAccept = useRef(false)

  const defaults = status?.defaults || LOCAL_MODEL_FALLBACK
  const modelId = defaults.modelId || LOCAL_MODEL_FALLBACK.modelId
  const bundled = Boolean(status?.bundled)

  /** Probe only — does not spawn Ollama (keeps Settings responsive). */
  const refreshStatus = useCallback(async () => {
    setChecking(true)
    try {
      const s = await withTimeout(
        Promise.resolve(window.dharaDesktop?.ollama?.status?.()),
        OLLAMA_IPC_TIMEOUT_MS,
        'Ollama status',
      )
      setStatus(s || null)
    } catch (err) {
      setStatus((prev) => prev || {
        reachable: false,
        bundled: true,
        error: err instanceof Error ? err.message : 'Could not check Ollama status.',
        defaults: LOCAL_MODEL_FALLBACK,
      })
    } finally {
      setChecking(false)
    }
  }, [])

  /** Explicit start — may spawn bundled ollama serve. */
  const startOllama = useCallback(async () => {
    setStarting(true)
    setChecking(true)
    try {
      const ensureFn = window.dharaDesktop?.ollama?.ensure
      const s = await withTimeout(
        Promise.resolve(
          typeof ensureFn === 'function'
            ? ensureFn()
            : window.dharaDesktop?.ollama?.status?.(),
        ),
        OLLAMA_IPC_TIMEOUT_MS,
        'Starting Ollama',
      )
      setStatus(s || null)
    } catch (err) {
      setStatus((prev) => ({
        ...(prev || {}),
        reachable: false,
        bundled: prev?.bundled ?? true,
        defaults: prev?.defaults || LOCAL_MODEL_FALLBACK,
        error: err instanceof Error ? err.message : 'Could not start Ollama.',
      }))
    } finally {
      setStarting(false)
      setChecking(false)
    }
  }, [])

  const startPull = useCallback(async () => {
    setTestNote('')
    try {
      // Ensure Ollama is up before pull (user intent).
      if (typeof window.dharaDesktop?.ollama?.ensure === 'function') {
        try {
          const s = await withTimeout(
            Promise.resolve(window.dharaDesktop.ollama.ensure()),
            OLLAMA_IPC_TIMEOUT_MS,
            'Starting Ollama',
          )
          if (s) setStatus(s)
        } catch {
          /* pullStart will surface errors */
        }
      }
      const ps = await window.dharaDesktop?.ollama?.pullStart?.()
      if (ps) setPull(ps)
      if (ps?.phase === 'success') void refreshStatus()
    } catch (err) {
      setPull({
        phase: 'error',
        percent: null,
        status: 'error',
        error: err instanceof Error ? err.message : String(err),
      })
    }
  }, [refreshStatus])

  useEffect(() => {
    void refreshStatus()
    let cancelled = false
    ;(async () => {
      try {
        const ps = await window.dharaDesktop?.ollama?.pullStatus?.()
        if (!cancelled && ps) setPull(ps)
      } catch {
        /* ignore */
      }
    })()
    const unsub = window.dharaDesktop?.ollama?.onPullProgress?.((payload) => {
      setPull(payload)
      if (payload?.phase === 'success') {
        void refreshStatus()
      }
    })
    return () => {
      cancelled = true
      if (typeof unsub === 'function') unsub()
    }
  }, [refreshStatus])

  const pulling = pull?.phase === 'pulling'
  const reachable = Boolean(status?.reachable)
  const versionOk = status?.versionOk !== false
  const modelPresent = Boolean(status?.modelPresent)
  const diskOk = status?.diskOk !== false
  const modelReady = reachable && versionOk && (modelPresent || pull?.phase === 'success')

  const onDownload = async () => {
    if (!confirmPull) {
      setConfirmPull(true)
      return
    }
    setConfirmPull(false)
    setTestNote('')
    try {
      const terms = await window.dharaDesktop?.gemma?.termsStatus?.()
      setTermsStatus(terms || null)
      if (terms && !terms.accepted) {
        pendingPullAfterAccept.current = true
        setTermsDialogOpen(true)
        return
      }
      await startPull()
    } catch (err) {
      setPull({
        phase: 'error',
        percent: null,
        status: 'error',
        error: err instanceof Error ? err.message : String(err),
      })
    }
  }

  const onCancelPull = async () => {
    try {
      const ps = await window.dharaDesktop?.ollama?.pullCancel?.()
      if (ps) setPull(ps)
    } catch {
      /* ignore */
    }
  }

  const inUse = Boolean(inUseModel) && inUseModel === modelId

  const onUseModel = () => {
    onUse({
      baseUrl: defaults.baseUrl || LOCAL_MODEL_FALLBACK.baseUrl,
      model: modelId,
    })
  }

  const onTest = async () => {
    setTesting(true)
    setTestNote('Loading the model into memory — this can take a minute on CPU.')
    try {
      const r = await withTimeout(
        Promise.resolve(window.dharaDesktop?.ollama?.testConnection?.()),
        90_000,
        'Connection test',
      )
      if (!r) {
        setTestNote('Could not run the connection test.')
        return
      }
      if (r.ok) {
        let msg = `Connection OK (${r.latencyMs} ms).`
        if (r.ramWarning) msg += ` ${r.ramWarning}`
        setTestNote(msg)
      } else {
        setTestNote(r.error || 'Connection test failed.')
      }
    } catch (err) {
      setTestNote(err instanceof Error ? err.message : String(err))
    } finally {
      setTesting(false)
    }
  }

  const percent = typeof pull?.percent === 'number' ? pull.percent : null

  return (
    <div className="flex flex-col gap-3">
      <ol className="flex flex-wrap gap-x-5 gap-y-1 text-[12.5px] text-ink-soft" aria-label="Local model setup steps">
        <li className={reachable && versionOk ? 'text-green' : 'font-semibold text-ink'}>
          1. Start Ollama{reachable && versionOk ? ' ✓' : ''}
        </li>
        <li className={modelReady ? 'text-green' : reachable && versionOk ? 'font-semibold text-ink' : ''}>
          2. Download {modelId}{modelReady ? ' ✓' : ''}
        </li>
        <li className={inUse ? 'text-green' : modelReady ? 'font-semibold text-ink' : ''}>
          3. Use it{inUse ? ' ✓' : ''}
        </li>
      </ol>

      {checking && !status && !starting ? (
        <div className="text-[13px] text-ink-soft">Checking local Ollama…</div>
      ) : null}

      {starting ? (
        <div className="text-[13px] text-ink-soft">Starting local Ollama…</div>
      ) : null}

      {!checking && !starting && !reachable ? (
        <div className="flex flex-col gap-3">
          <div className="text-[13px] text-ink-soft">
            {bundled
              ? (status?.error
                || 'Local Ollama is not running. Click Start when you want to use a local model.')
              : `Ollama is not available at ${defaults.baseUrl?.replace(/\/v1$/, '') || 'http://127.0.0.1:11434'}. This build has no bundled runtime — install Ollama yourself, start it, then check again.`}
          </div>
          <div className="flex flex-wrap gap-3">
            {!bundled ? (
              <Button
                variant="secondary"
                onClick={() => { void window.dharaDesktop?.ollama?.openDownloadPage?.() }}
              >
                Open Ollama download page
              </Button>
            ) : null}
            {bundled ? (
              <Button onClick={() => { void startOllama() }} disabled={starting}>
                Start local Ollama
              </Button>
            ) : null}
            <Button variant="secondary" onClick={() => { void refreshStatus() }} disabled={starting}>
              Check again
            </Button>
          </div>
        </div>
      ) : null}

      {reachable && !versionOk ? (
        <div className="flex flex-col gap-3">
          <div className="text-[13px] text-coral">
            {status?.versionWarning ||
              'Please update Ollama to 0.6 or newer to use Gemma 3 1B.'}
          </div>
          <div className="flex flex-wrap gap-3">
            {!bundled ? (
              <Button
                variant="secondary"
                onClick={() => { void window.dharaDesktop?.ollama?.openDownloadPage?.() }}
              >
                Open Ollama download page
              </Button>
            ) : null}
            <Button variant="secondary" onClick={() => { void refreshStatus() }}>
              Check again
            </Button>
          </div>
        </div>
      ) : null}

      {reachable && versionOk && status?.versionWarning ? (
        <div className="text-[13px] text-ink-soft">{status.versionWarning}</div>
      ) : null}

      {reachable && versionOk && !modelPresent && !pulling && pull?.phase !== 'success' ? (
        <div className="flex flex-col gap-3">
          {!diskOk ? (
            <div className="text-[13px] text-coral">
              {status?.diskMessage || 'Not enough free disk space to download the model.'}
            </div>
          ) : null}
          {confirmPull ? (
            <div className="text-[13px] text-ink-soft">
              This downloads about {defaults.approxSizeLabel || '~800 MB'}. Continue only if you have
              enough disk space and a stable network.
            </div>
          ) : (
            <div className="text-[13px] text-ink-soft">
              Download <span className="font-medium text-ink">{modelId}</span> (
              {defaults.approxSizeLabel || '~800 MB'}) to use a local CPU model.
            </div>
          )}
          {pull?.phase === 'error' || pull?.phase === 'cancelled' ? (
            <div className="text-[13px] text-coral">
              {pull.error ||
                'Download interrupted. It is safe to retry — Ollama will resume.'}
            </div>
          ) : null}
          <div className="flex flex-wrap gap-3">
            <Button
              onClick={() => { void onDownload() }}
              disabled={!diskOk}
            >
              {confirmPull ? `Download ${modelId}` : `Prepare ${modelId} download`}
            </Button>
            {confirmPull ? (
              <Button variant="secondary" onClick={() => setConfirmPull(false)}>
                Cancel
              </Button>
            ) : null}
            <Button variant="secondary" onClick={() => { void refreshStatus() }}>
              Refresh status
            </Button>
          </div>
        </div>
      ) : null}

      {pulling ? (
        <div className="flex flex-col gap-3">
          <div className="text-[13px] text-ink-soft">
            Downloading {modelId}… {pull?.status || ''}
            {percent != null ? ` (${percent}%)` : ''}
          </div>
          <div className="h-2 w-full overflow-hidden rounded-full bg-line">
            <div
              className="h-full rounded-full bg-teal transition-all duration-300"
              style={{
                width: percent != null ? `${percent}%` : '30%',
                opacity: percent != null ? 1 : 0.5,
              }}
            />
          </div>
          <Button variant="secondary" onClick={() => { void onCancelPull() }}>
            Cancel download
          </Button>
        </div>
      ) : null}

      {modelReady ? (
        <div className="flex flex-col gap-3">
          <div className="text-[13px] text-green">
            {inUse
              ? `${modelId} is downloaded and in use for AI assistance.`
              : `${modelId} is downloaded and ready.`}
          </div>
          <div className="flex flex-wrap gap-3">
            {!inUse ? (
              <Button onClick={onUseModel} loading={saving}>Use {modelId}</Button>
            ) : null}
            <Button variant="secondary" disabled={testing} onClick={() => { void onTest() }}>
              {testing ? 'Testing…' : 'Test connection'}
            </Button>
            <Button variant="secondary" onClick={() => { void refreshStatus() }}>
              Refresh status
            </Button>
          </div>
          {testNote ? <div className="text-[13px] text-ink-soft">{testNote}</div> : null}
        </div>
      ) : null}

      <GemmaTermsDialog
        open={termsDialogOpen}
        status={termsStatus}
        allowDecline
        onAccepted={() => {
          setTermsDialogOpen(false)
          const shouldPull = pendingPullAfterAccept.current
          pendingPullAfterAccept.current = false
          if (shouldPull) void startPull()
        }}
        onDeclined={() => {
          setTermsDialogOpen(false)
          pendingPullAfterAccept.current = false
          setPull({
            phase: 'error',
            percent: null,
            status: 'error',
            error: 'Gemma terms declined — local model download requires acceptance.',
          })
        }}
      />
    </div>
  )
}
