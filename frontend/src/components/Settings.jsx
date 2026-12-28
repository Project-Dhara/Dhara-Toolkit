'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { CheckCircle2, Clock, X } from 'lucide-react'
import Button from './ui/Button'
import { METADATA_COLUMNS } from './console/MetadataSheetGrid'
import {
  getDatasetIdConfig,
  setDatasetIdConfig as persistDatasetIdConfig,
  statisticsShortForm,
  getMetadataRequiredFields,
  setMetadataRequiredFields as persistMetadataRequiredFields,
  getMetadataStandard,
  setMetadataStandard as persistMetadataStandard,
  getNmdsRequiredFields,
  setNmdsRequiredFields as persistNmdsRequiredFields,
  buildDefaultNmdsRequiredFields,
  withMandatoryNmdsRequiredFields,
  getSdgRequiredFields,
  setSdgRequiredFields as persistSdgRequiredFields,
  buildDefaultSdgRequiredFields,
  METADATA_STANDARD_OPTIONS,
  STATISTICS_OPTIONS,
  getCustomDataCategories,
  addCustomDataCategory,
  DATASET_ID_SEPARATOR,
  isDatasetIdConfigComplete,
} from '../lib/settingsConfig'
import { SDG_TOPICS } from '../lib/sdgConcepts'
import { isNmdsMandatoryItem, NMDS_TOPICS } from '../lib/nmdsConcepts'
import { withAuthHeaders } from '../lib/auth'
import FileUpload from './FileUpload'
import GemmaTermsDialog from './GemmaTermsDialog'

const PROVIDERS = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'self-hosted', label: 'Self-hosted' },
]
const ROLES = ['Administrator', 'Data Steward', 'Data User']

function LicensesCard() {
  const [status, setStatus] = useState(null)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [note, setNote] = useState('')

  const refresh = useCallback(async () => {
    try {
      const s = await window.dharaDesktop?.gemma?.termsStatus?.()
      setStatus(s || null)
    } catch {
      setStatus(null)
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  if (!window.dharaDesktop?.gemma) return null

  const accepted = Boolean(status?.accepted)
  const declined = Boolean(status?.declined)

  return (
    <div className="flex flex-col gap-[18px] rounded-2xl border border-line/90 bg-surface p-6">
      <div className="flex flex-col gap-1">
        <div className="text-[16px] font-semibold tracking-tight text-ink">Licenses</div>
        <div className="text-sm text-ink-soft">
          Dhara is Apache-2.0. EmbeddingGemma and optional local Gemma chat require Google&apos;s Gemma
          Terms of Use and Prohibited Use Policy.
        </div>
      </div>
      {declined && !accepted ? (
        <div className="rounded-lg border border-[#f3c98b] bg-[#fffaf1] px-3 py-2 text-[13px] text-[#8a5a12]">
          You declined Gemma terms. NCO matching stays keyword-only until you accept.
        </div>
      ) : null}
      <div className="text-[13px] text-ink-soft">
        Status:{' '}
        <span className="font-semibold text-ink">
          {accepted ? 'Accepted' : declined ? 'Declined' : 'Not accepted'}
        </span>
      </div>
      <div className="flex flex-wrap gap-3">
        <Button
          variant="secondary"
          onClick={() => {
            setDialogOpen(true)
            setNote('')
          }}
        >
          {accepted ? 'View Gemma terms' : 'Review & accept Gemma terms'}
        </Button>
        <Button
          variant="secondary"
          onClick={() => void window.dharaDesktop?.gemma?.openExternalTerms?.('terms')}
        >
          Open terms online
        </Button>
      </div>
      {note ? <div className="text-[13px] text-ink-soft">{note}</div> : null}
      <GemmaTermsDialog
        open={dialogOpen}
        status={status}
        allowDecline={!accepted}
        onAccepted={() => {
          setDialogOpen(false)
          setNote('Gemma terms accepted. Semantic NCO will load on the next match.')
          void refresh()
        }}
        onDeclined={() => {
          setDialogOpen(false)
          setNote('Gemma terms declined.')
          void refresh()
        }}
      />
    </div>
  )
}

function DesktopSupportCard({ fieldLabelClass: _fieldLabelClass }) {
  const [diagNote, setDiagNote] = useState('')

  return (
    <div className="flex flex-col gap-[18px] rounded-2xl border border-line/90 bg-surface p-6">
      <div className="flex flex-col gap-1">
        <div className="text-[16px] font-semibold tracking-tight text-ink">Desktop help</div>
        <div className="text-sm text-ink-soft">
          Cloud API keys are recommended. Local Ollama is optional and starts only when you use a local
          model. Prefer about 1.2 GB free RAM before large PDF jobs.
        </div>
      </div>
      <div className="flex flex-wrap gap-3">
        <Button
          variant="secondary"
          onClick={() => { void window.dharaDesktop?.openLogsFolder?.() }}
        >
          Open logs folder
        </Button>
        <Button
          variant="secondary"
          onClick={async () => {
            try {
              await window.dharaDesktop?.copyDiagnostics?.()
              setDiagNote('Diagnostics copied to the clipboard.')
            } catch {
              setDiagNote('Could not copy diagnostics.')
            }
          }}
        >
          Copy diagnostics
        </Button>
      </div>
      {diagNote ? <div className="text-[13px] text-ink-soft">{diagNote}</div> : null}
    </div>
  )
}

const LOCAL_MODEL_FALLBACK = {
  modelId: 'gemma3:1b',
  baseUrl: 'http://127.0.0.1:11434/v1',
  approxSizeLabel: '~800 MB',
}

/**
 * Desktop-only guided flow for optional Gemma 3 1B via bundled (or system) Ollama.
 * Never auto-saves LLM credentials — only fills the form on explicit click.
 */
const OLLAMA_IPC_TIMEOUT_MS = 20000

function withTimeout(promise, ms, label) {
  return Promise.race([
    promise,
    new Promise((_, reject) => {
      setTimeout(() => reject(new Error(`${label} timed out after ${Math.round(ms / 1000)}s`)), ms)
    }),
  ])
}

function LocalModelCard({ applyLocalModel }) {
  const [status, setStatus] = useState(null)
  const [checking, setChecking] = useState(true)
  const [starting, setStarting] = useState(false)
  const [pull, setPull] = useState(null)
  const [confirmPull, setConfirmPull] = useState(false)
  const [testNote, setTestNote] = useState('')
  const [testing, setTesting] = useState(false)
  const [fillNote, setFillNote] = useState('')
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
    setFillNote('')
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

  const onDownload = async () => {
    if (!confirmPull) {
      setConfirmPull(true)
      return
    }
    setConfirmPull(false)
    setTestNote('')
    setFillNote('')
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

  const onUseModel = () => {
    applyLocalModel({
      provider: 'self-hosted',
      baseUrl: defaults.baseUrl || LOCAL_MODEL_FALLBACK.baseUrl,
      model: modelId,
      apiKeyPlaceholder: 'ollama',
    })
    setFillNote('Form filled. Click “Save key” above to persist.')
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
    <div className="flex flex-col gap-[18px] rounded-2xl border border-line/90 bg-surface p-6">
      <div className="flex flex-col gap-1">
        <div className="text-[16px] font-semibold tracking-tight text-ink">
          Run a local model (optional)
        </div>
        <div className="text-sm text-ink-soft">
          Use Gemma 3 1B on your PC via Ollama. Dhara ships Ollama and starts it when you choose
          Start below; the model (~800 MB) downloads on first use. Cloud keys are still recommended on
          8 GB machines.
        </div>
      </div>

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

      {reachable && versionOk && (modelPresent || pull?.phase === 'success') ? (
        <div className="flex flex-col gap-3">
          <div className="text-[13px] text-green">
            {modelId} is available in Ollama.
          </div>
          <div className="flex flex-wrap gap-3">
            <Button onClick={onUseModel}>Use this model in the form</Button>
            <Button variant="secondary" disabled={testing} onClick={() => { void onTest() }}>
              {testing ? 'Testing…' : 'Test connection'}
            </Button>
            <Button variant="secondary" onClick={() => { void refreshStatus() }}>
              Refresh status
            </Button>
          </div>
          {fillNote ? <div className="text-[13px] text-ink-soft">{fillNote}</div> : null}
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

/** Accordion groups for metadata sheet required-field toggles (same UI as NMDS). */
const METADATA_SHEET_SECTIONS = [
  {
    id: 'core',
    title: 'Core fields',
    items: METADATA_COLUMNS
      .filter((c) => c.type === 'badge')
      .map((c) => ({ key: c.key, label: c.label })),
  },
  {
    id: 'dates',
    title: 'Dates',
    items: METADATA_COLUMNS
      .filter((c) => c.type === 'date')
      .map((c) => ({ key: c.key, label: c.label })),
  },
  {
    id: 'narrative',
    title: 'Narrative',
    items: METADATA_COLUMNS
      .filter((c) => c.type === 'long')
      .map((c) => ({ key: c.key, label: c.label })),
  },
  {
    id: 'catalogue',
    title: 'Catalogue options',
    items: [
      { key: 'owner', label: 'Owner' },
      { key: 'autoTagDomain', label: 'Tag domain' },
    ],
  },
]

const ALL_METADATA_SHEET_FIELDS = METADATA_SHEET_SECTIONS.flatMap((section) => section.items)

function normalizeMetadataRequiredFields(stored) {
  const base = Object.fromEntries(ALL_METADATA_SHEET_FIELDS.map((f) => [f.key, false]))
  return { ...base, ...(stored && typeof stored === 'object' ? stored : {}) }
}

/** Stronger All / None controls for metadata required-field panels. */
const META_ALL_BTN_CLASS =
  'inline-flex h-7 items-center rounded-md border border-teal bg-sage px-2.5 text-[12px] font-semibold text-teal-deep transition-colors hover:bg-teal hover:text-white'
const META_NONE_BTN_CLASS =
  'inline-flex h-7 items-center rounded-md border border-line bg-white px-2.5 text-[12px] font-semibold text-ink transition-colors hover:border-coral/55 hover:bg-[#fff5f5] hover:text-coral'
const META_ALL_FIELDS_BTN_CLASS =
  'inline-flex h-6 items-center rounded-md border border-teal/70 bg-sage/70 px-2 text-[11.5px] font-semibold text-teal-deep transition-colors hover:bg-teal hover:text-white'
const META_NONE_FIELDS_BTN_CLASS =
  'inline-flex h-6 items-center rounded-md border border-line bg-white px-2 text-[11.5px] font-semibold text-ink-soft transition-colors hover:border-coral/55 hover:bg-[#fff5f5] hover:text-coral'

const CONFIG_TABS = [
  { key: 'dataset', label: 'Dataset ID configuration' },
  { key: 'metadata', label: 'Metadata configuration' },
  { key: 'classification', label: 'Classification code configuration' },
]

const NMDS_2_PDF_URL = 'https://www.mospi.gov.in/sites/default/files/NMDS%202.0_05122024.pdf'
const NMDS_LOCKED_FIELD_MESSAGE = 'The selected field is mandatory as per National Metadata Structure 2.0'

function defaultNameFromFile(file) {
  if (!file?.name) return ''
  return file.name.replace(/\.csv$/i, '').replace(/[_-]+/g, ' ').trim()
}

// LLM provider/key + user info. API key is loaded decrypted from Postgres via
// GET /api/llm-key (AppContext); classification standards also in Postgres.
const VALID_TABS = new Set(CONFIG_TABS.map((t) => t.key))

export default function Settings({
  settings,
  onSettingsChange,
  keySaved,
  llmCryptoError = false,
  onSaveKey,
  user,
  onUserChange,
  initialTab,
}) {
  const [local, setLocal] = useState(settings)
  const [standards, setStandards] = useState([])
  // Read-only bundled code lists (e.g. Delhi LGD) — pre-configured, not selectable or removable.
  const [referenceStandards, setReferenceStandards] = useState([])
  const [standardsLoading, setStandardsLoading] = useState(false)
  const [standardsError, setStandardsError] = useState('')
  const [standardsBusy, setStandardsBusy] = useState(false)
  const [addingStandard, setAddingStandard] = useState(false)
  const [pendingFile, setPendingFile] = useState(null)
  const [pendingName, setPendingName] = useState('')
  const [activeTab, setActiveTab] = useState(
    () => (VALID_TABS.has(initialTab) ? initialTab : 'dataset'),
  )
  const [datasetIdConfig, setDatasetIdConfig] = useState(getDatasetIdConfig)
  const [savedDatasetIdConfig, setSavedDatasetIdConfig] = useState(getDatasetIdConfig)
  const [customDataCategories, setCustomDataCategories] = useState(getCustomDataCategories)
  // Field-level "required" hints appear only after the steward has touched a field.
  const [datasetIdTouched, setDatasetIdTouched] = useState({})
  const [extraRequiredFields, setExtraRequiredFields] = useState(
    () => normalizeMetadataRequiredFields(getMetadataRequiredFields()),
  )
  const [savedRequiredFields, setSavedRequiredFields] = useState(
    () => normalizeMetadataRequiredFields(getMetadataRequiredFields()),
  )
  const [nmdsRequiredFields, setNmdsRequiredFields] = useState(() => withMandatoryNmdsRequiredFields(getNmdsRequiredFields()))
  const [savedNmdsRequiredFields, setSavedNmdsRequiredFields] = useState(() => withMandatoryNmdsRequiredFields(getNmdsRequiredFields()))
  const [nmdsLockedBanner, setNmdsLockedBanner] = useState(false)
  const [sdgRequiredFields, setSdgRequiredFields] = useState(getSdgRequiredFields)
  const [savedSdgRequiredFields, setSavedSdgRequiredFields] = useState(getSdgRequiredFields)
  const [selectedMetadataSection, setSelectedMetadataSection] = useState(null)
  const [selectedNmdsSection, setSelectedNmdsSection] = useState(null)
  const [selectedSdgSection, setSelectedSdgSection] = useState(null)
  /** Under Metadata (NMDS): switch between sheet-field config and NMDS concept sections. */
  const [nmdsConfigView, setNmdsConfigView] = useState('sheet') // 'sheet' | 'nmds'
  const [metadataStandard, setMetadataStandard] = useState(getMetadataStandard)
  const [savedMetadataStandard, setSavedMetadataStandard] = useState(getMetadataStandard)

  // AppContext loads the decrypted key from GET /api/llm-key — keep the form in sync.
  useEffect(() => {
    setLocal(settings)
  }, [settings])

  useEffect(() => {
    if (VALID_TABS.has(initialTab)) setActiveTab(initialTab)
  }, [initialTab])

  const setDatasetIdField = (key) => (e) => setDatasetIdConfig((prev) => ({ ...prev, [key]: e.target.value }))
  const touchDatasetIdField = (key) => () => setDatasetIdTouched((prev) => ({ ...prev, [key]: true }))

  const setField = (key) => (e) => {
    const value = e.target.value
    const prevProvider = String(local.provider || '').trim()
    const next = { ...local, [key]: value }
    // Switching away from self-hosted: drop Ollama endpoint fields so Save
    // cannot re-persist a leftover localhost base_url with an OpenAI key.
    if (key === 'provider' && value !== 'self-hosted') {
      next.baseUrl = ''
      next.model = ''
      // Fresh cloud pick from None / self-hosted: start with an empty key so the
      // newly mounted password field is not filled by browser autofill leftovers
      // or the self-hosted "ollama" placeholder.
      if (!prevProvider || prevProvider === 'self-hosted'
          || String(next.apiKey || '').trim().toLowerCase() === 'ollama') {
        next.apiKey = ''
      }
    }
    // Self-hosted hides the API key field; clear any leftover cloud key from the form.
    if (key === 'provider' && value === 'self-hosted') {
      next.apiKey = ''
    }
    setLocal(next)
    onSettingsChange(next)
  }
  const setUserField = (key) => (e) => onUserChange({ ...user, [key]: e.target.value })

  const providerChosen = Boolean(String(local.provider || '').trim())
  const selfHosted = String(local.provider || '').trim() === 'self-hosted'
  const hasUnsavedSelfHosted = selfHosted && Boolean(
    String(local.baseUrl || '').trim() || String(local.model || '').trim(),
  )
  const clearingProvider = !providerChosen && keySaved
  const status = llmCryptoError
    ? 'Stored key could not be decrypted — enter a new key'
    : clearingProvider
      ? 'Unsaved changes'
      : keySaved
        ? 'Key saved'
        : !providerChosen
          ? 'No provider configured'
          : (local.apiKey || hasUnsavedSelfHosted)
            ? 'Unsaved changes'
            : 'No key configured'
  const statusClass = llmCryptoError
    ? 'settings-key-status-warn'
    : keySaved && !clearingProvider
      ? 'settings-key-status-ok'
      : clearingProvider || local.apiKey || hasUnsavedSelfHosted
        ? 'settings-key-status-warn'
        : 'settings-key-status-none'

  const datasetIdDirty = JSON.stringify(datasetIdConfig) !== JSON.stringify(savedDatasetIdConfig)
  // Prefix, separator and data category are all mandatory: never save a partial config.
  const datasetIdComplete = isDatasetIdConfigComplete(datasetIdConfig)
  const prefixMissing = !String(datasetIdConfig.prefix || '').trim()
  const statisticsMissing = !String(datasetIdConfig.statistics || '').trim()
  const datasetIdMissingLabels = [
    prefixMissing ? 'Prefix' : null,
    statisticsMissing ? 'Data Category' : null,
  ].filter(Boolean)
  const datasetIdStatus = !datasetIdComplete
    ? `${datasetIdMissingLabels.join(' and ')} ${datasetIdMissingLabels.length > 1 ? 'are' : 'is'} required`
    : datasetIdDirty
      ? 'Unsaved changes'
      : 'Configuration saved'
  const requiredFieldsDirty = JSON.stringify(extraRequiredFields) !== JSON.stringify(savedRequiredFields)
  const nmdsFieldsDirty = JSON.stringify(nmdsRequiredFields) !== JSON.stringify(savedNmdsRequiredFields)
  const sdgFieldsDirty = JSON.stringify(sdgRequiredFields) !== JSON.stringify(savedSdgRequiredFields)
  const metadataStandardDirty = metadataStandard !== savedMetadataStandard
  const metadataConfigDirty = requiredFieldsDirty || nmdsFieldsDirty || sdgFieldsDirty || metadataStandardDirty
  const pendingDirty = Boolean(pendingFile && pendingName.trim())

  const loadStandards = useCallback(async () => {
    setStandardsLoading(true)
    setStandardsError('')
    try {
      const res = await fetch('/api/catalogue/classification-standards', withAuthHeaders())
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Failed to load classification standards')
      setStandards(Array.isArray(data.standards) ? data.standards : [])
      setReferenceStandards(Array.isArray(data.reference_standards) ? data.reference_standards : [])
    } catch (err) {
      setStandardsError(err.message || 'Failed to load classification standards')
    } finally {
      setStandardsLoading(false)
    }
  }, [])

  useEffect(() => {
    if (activeTab === 'classification') {
      loadStandards()
    }
  }, [activeTab, loadStandards])

  const saveDatasetIdConfig = () => {
    if (!isDatasetIdConfigComplete(datasetIdConfig)) {
      setDatasetIdTouched({ prefix: true, statistics: true })
      return
    }
    const next = {
      ...datasetIdConfig,
      prefix: String(datasetIdConfig.prefix || '').trim(),
      statistics: String(datasetIdConfig.statistics || '').trim(),
    }
    persistDatasetIdConfig(next)
    setDatasetIdConfig(next)
    setSavedDatasetIdConfig(next)
    addCustomDataCategory(next.statistics)
    setCustomDataCategories(getCustomDataCategories())
  }

  const saveMetadataConfig = () => {
    persistMetadataRequiredFields(extraRequiredFields)
    setSavedRequiredFields(extraRequiredFields)
    const nextNmdsRequiredFields = withMandatoryNmdsRequiredFields(nmdsRequiredFields)
    persistNmdsRequiredFields(nextNmdsRequiredFields)
    setNmdsRequiredFields(nextNmdsRequiredFields)
    setSavedNmdsRequiredFields(nextNmdsRequiredFields)
    persistSdgRequiredFields(sdgRequiredFields)
    setSavedSdgRequiredFields(sdgRequiredFields)
    persistMetadataStandard(metadataStandard)
    setSavedMetadataStandard(metadataStandard)
  }

  const setMetadataSectionFields = (section, value) => {
    if (!section?.items?.length) return
    setExtraRequiredFields((prev) => {
      const next = { ...prev }
      for (const item of section.items) {
        if (item?.key) next[item.key] = value
      }
      return next
    })
  }

  const showNmdsLockedFieldBanner = () => {
    setNmdsLockedBanner(true)
  }

  const setNmdsSectionFields = (topic, value) => {
    if (!topic?.items?.length) return
    const configurable = topic.items.filter((item) => item?.concept && !isNmdsMandatoryItem(item.item_no))
    if (!configurable.length) {
      showNmdsLockedFieldBanner()
      return
    }
    setNmdsRequiredFields((prev) => withMandatoryNmdsRequiredFields({
      ...prev,
      ...Object.fromEntries(configurable.map((item) => [item.concept, value])),
    }))
  }

  const setNmdsRequiredFieldsLocked = (updater) => {
    setNmdsRequiredFields((prev) => {
      const next = typeof updater === 'function' ? updater(prev) : updater
      return withMandatoryNmdsRequiredFields(next)
    })
  }

  const setSdgSectionFields = (topic, value) => {
    if (!topic?.items?.length) return
    setSdgRequiredFields((prev) => {
      const next = { ...prev }
      for (const item of topic.items) {
        if (item?.concept) next[item.concept] = value
      }
      return next
    })
  }

  const resetPendingUpload = () => {
    setPendingFile(null)
    setPendingName('')
    setAddingStandard(false)
  }

  const saveClassificationStandard = async () => {
    if (!pendingFile || !pendingName.trim()) return
    setStandardsBusy(true)
    setStandardsError('')
    try {
      const fd = new FormData()
      fd.append('name', pendingName.trim())
      fd.append('file', pendingFile)
      fd.append('select', 'true')
      const res = await fetch('/api/catalogue/classification-standards', withAuthHeaders({ method: 'POST', body: fd }))
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Upload failed')
      resetPendingUpload()
      await loadStandards()
    } catch (err) {
      setStandardsError(err.message || 'Upload failed')
    } finally {
      setStandardsBusy(false)
    }
  }

  const selectStandard = async (id) => {
    setStandardsBusy(true)
    setStandardsError('')
    try {
      const res = await fetch(
        `/api/catalogue/classification-standards/${id}/select`,
        withAuthHeaders({ method: 'POST' }),
      )
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Could not select standard')
      await loadStandards()
    } catch (err) {
      setStandardsError(err.message || 'Could not select standard')
    } finally {
      setStandardsBusy(false)
    }
  }

  const removeStandard = async (id) => {
    setStandardsBusy(true)
    setStandardsError('')
    try {
      const res = await fetch(
        `/api/catalogue/classification-standards/${id}`,
        withAuthHeaders({ method: 'DELETE' }),
      )
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Could not delete standard')
      await loadStandards()
    } catch (err) {
      setStandardsError(err.message || 'Could not delete standard')
    } finally {
      setStandardsBusy(false)
    }
  }

  const inputClass =
    'h-10 rounded-xl border border-line-strong bg-surface px-3 font-body text-[14.5px] text-ink transition-all duration-dhara ease-dhara outline-none focus:border-teal focus:shadow-focus-ring'
  const fieldLabelClass = 'text-[13px] font-medium text-ink'
  const statusToneClass = { ok: 'text-[13px] text-green', warn: 'text-[13px] text-yellow', none: 'text-[13px] text-ink-muted' }

  return (
    <div className="flex w-full flex-col gap-7">
      <div className="flex flex-col gap-1.5">
        <div className="dhara-page-title">Settings</div>
      </div>

      <div className="flex flex-col gap-[18px] rounded-2xl border border-line/90 bg-surface p-6">
        <div className="flex flex-col gap-1">
          <div className="text-[16px] font-semibold tracking-tight text-ink">LLM</div>
          <div className="text-sm text-ink-soft">
            One API key powers metadata auto-fill, NCO matching suggestions, and other AI assists.
            A cloud provider key is recommended; optional local models are configured below on desktop.
            Save the key here before AI-assisted steps.
          </div>
        </div>
        <div className={`grid gap-4 ${providerChosen && !selfHosted ? 'grid-cols-2' : 'grid-cols-1'}`}>
          <div className="flex min-w-0 flex-col gap-1.5">
            <label className={fieldLabelClass}>Provider</label>
            <select className={`${inputClass} w-full`} value={local.provider || ''} onChange={setField('provider')}>
              <option value="">None</option>
              {PROVIDERS.map((p) => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </select>
          </div>
          {providerChosen && !selfHosted ? (
            <div className="flex min-w-0 flex-col gap-1.5">
              <label className={fieldLabelClass} htmlFor="dhara-llm-api-key">API key</label>
              <input
                key={`llm-key-${local.provider || 'none'}`}
                id="dhara-llm-api-key"
                name="dhara-llm-api-key"
                className={`${inputClass} w-full`}
                type="password"
                value={local.apiKey}
                onChange={setField('apiKey')}
                autoComplete="new-password"
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
                data-1p-ignore="true"
                data-lpignore="true"
                data-form-type="other"
              />
            </div>
          ) : null}
        </div>
        {selfHosted ? (
          <div className="grid grid-cols-2 gap-4">
            <div className="flex flex-col gap-1.5">
              <label className={fieldLabelClass}>Base URL</label>
              <input
                className={inputClass}
                type="text"
                value={local.baseUrl || ''}
                onChange={setField('baseUrl')}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <label className={fieldLabelClass}>Model</label>
              <input
                className={inputClass}
                type="text"
                value={local.model || ''}
                onChange={setField('model')}
                autoComplete="off"
                spellCheck={false}
              />
              <div className="text-[12px] text-ink-muted">
                Small CPU models (e.g. gemma3:1b) recommended on 8 GB RAM systems.
              </div>
            </div>
          </div>
        ) : null}
        <div className="flex items-center gap-3.5">
          <Button
            onClick={() => {
              // Persist the form's local value (not a click event / stale context).
              // None: clears the stored key. Self-hosted: AppContext fills ollama when blank.
              onSaveKey(local)
            }}
          >
            Save key
          </Button>
          <span className={statusClass === 'settings-key-status-ok' ? statusToneClass.ok : statusClass === 'settings-key-status-warn' ? statusToneClass.warn : statusToneClass.none}>{status}</span>
        </div>
      </div>

      {typeof window !== 'undefined' && window.dharaDesktop?.isDesktop ? (
        <LocalModelCard
          applyLocalModel={({ provider, baseUrl, model }) => {
            // API key field is hidden for self-hosted; Save injects the ollama placeholder.
            setLocal((prev) => ({
              ...prev,
              provider,
              baseUrl,
              model,
              apiKey: '',
            }))
          }}
        />
      ) : null}

      <div className="flex flex-col gap-[18px] rounded-2xl border border-line/90 bg-surface p-6">
        <div className="flex gap-2" role="tablist" aria-label="Configuration sections">
          {CONFIG_TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={activeTab === t.key}
              className={`dhara-tab h-9 min-w-0 flex-1 rounded-xl px-3 text-sm font-semibold ${
                activeTab === t.key
                  ? 'border-transparent bg-teal-deep text-cream shadow-sm'
                  : 'border-line bg-mist text-ink-soft hover:bg-sage hover:text-teal-deep'
              }`}
              onClick={() => setActiveTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div key={activeTab} className="dhara-tab-panel flex flex-col gap-[18px]" role="tabpanel">
        {activeTab === 'dataset' && (
          <>
            <div className="-mt-2.5 text-sm text-ink-soft">Controls how new dataset IDs are generated.</div>
            <div className="grid grid-cols-2 gap-4">
              <div className="flex flex-col gap-1.5">
                <label className={fieldLabelClass} htmlFor="dataset-id-prefix">
                  Prefix <span className="text-coral" aria-hidden="true">*</span>
                </label>
                <input
                  id="dataset-id-prefix"
                  className={`${inputClass} placeholder:text-ink-soft/60 ${datasetIdTouched.prefix && prefixMissing ? 'border-coral' : ''}`}
                  type="text"
                  required
                  aria-required="true"
                  aria-invalid={datasetIdTouched.prefix && prefixMissing ? 'true' : undefined}
                  aria-describedby="dataset-id-prefix-help"
                  placeholder="e.g. DDI_DEL_DES"
                  value={datasetIdConfig.prefix}
                  onChange={setDatasetIdField('prefix')}
                  onBlur={touchDatasetIdField('prefix')}
                />
                {datasetIdTouched.prefix && prefixMissing ? (
                  <div id="dataset-id-prefix-help" className="text-[12px] text-coral">Prefix is required.</div>
                ) : (
                  <div id="dataset-id-prefix-help" className="text-[12px] text-ink-muted">
                    Catalogue code, state, and department, joined by underscores (e.g. DDI_DEL_DES).
                  </div>
                )}
              </div>
              <div className="flex flex-col gap-1.5">
                <label className={fieldLabelClass}>
                  Separator <span className="text-coral" aria-hidden="true">*</span>
                </label>
                <input
                  className={`${inputClass} cursor-not-allowed bg-cream/60 text-ink-soft`}
                  type="text"
                  readOnly
                  aria-readonly="true"
                  value={DATASET_ID_SEPARATOR}
                />
                <div className="text-[12px] text-ink-muted">Fixed — every dataset ID uses an underscore.</div>
              </div>
              <div className="flex flex-col gap-1.5">
                <label className={fieldLabelClass} htmlFor="dataset-id-data-category">
                  Data Category <span className="text-coral" aria-hidden="true">*</span>
                </label>
                <input
                  id="dataset-id-data-category"
                  className={`${inputClass} ${datasetIdTouched.statistics && statisticsMissing ? 'border-coral' : ''}`}
                  type="text"
                  list="dataset-id-data-category-options"
                  required
                  aria-required="true"
                  aria-invalid={datasetIdTouched.statistics && statisticsMissing ? 'true' : undefined}
                  placeholder="Select or type a data category"
                  value={datasetIdConfig.statistics}
                  onChange={setDatasetIdField('statistics')}
                  onBlur={touchDatasetIdField('statistics')}
                />
                <datalist id="dataset-id-data-category-options">
                  {[...STATISTICS_OPTIONS, ...customDataCategories].map((opt) => (
                    <option key={opt} value={opt} />
                  ))}
                </datalist>
                {datasetIdTouched.statistics && statisticsMissing ? (
                  <div className="text-[12px] text-coral">Data Category is required.</div>
                ) : (
                  <div className="text-[12px] text-ink-muted">
                    Pick from the list or type your own. Short form goes in the ID
                    (e.g. Vital Statistics → VS; custom names use their initials).
                  </div>
                )}
              </div>
            </div>
            <div className="rounded-lg border border-line bg-[#FFFCF6] px-3 py-2.5 text-[12.5px] text-ink-soft">
              <div className="text-[12px] font-semibold text-ink">How a dataset ID is built</div>
              <div className="mt-1.5 font-mono text-[11.5px] leading-relaxed text-ink">
                Prefix · Data Category
              </div>
              <div className="mt-1 font-mono text-[12px] font-semibold text-ink">
                {(() => {
                  const sep = datasetIdConfig.separator || '_'
                  const prefix = String(datasetIdConfig.prefix || '').trim() || 'DDI_DEL_DES'
                  const stats = statisticsShortForm(datasetIdConfig.statistics)
                  return [prefix, stats].join(sep)
                })()}
              </div>
              <span className="mt-1.5 block text-[11.5px] leading-snug">
                Example: catalogue code DDI, state DEL, department DES, then data category short form
                ({statisticsShortForm(datasetIdConfig.statistics)}). The Prefix field is the first three
                parts; Data Category is chosen above. Every dataset gets its own unique ID with this start.
                Assigned at extraction, shown in Preview, kept at publish.
                {!datasetIdComplete
                  ? ' Uploads stay blocked until Prefix and Data Category are saved.'
                  : ''}
              </span>
            </div>
            <div className="flex items-center gap-3.5">
              <Button disabled={!datasetIdDirty || !datasetIdComplete} onClick={saveDatasetIdConfig}>
                Save configuration
              </Button>
              <span
                className={!datasetIdComplete || datasetIdDirty ? statusToneClass.warn : statusToneClass.ok}
                role="status"
              >
                {datasetIdStatus}
              </span>
            </div>
          </>
        )}

        {activeTab === 'metadata' && (
          <>
            <div className="-mt-2.5 text-sm text-ink-soft">Choose the metadata standard and which fields are required when a dataset is submitted.</div>
            <div className="flex flex-col gap-2.5">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {METADATA_STANDARD_OPTIONS.map((opt) => {
                  const selected = metadataStandard === opt.value
                  const blurb = opt.value === 'sdg'
                    ? 'Configure SDG indicator fields for catalogue publication.'
                    : 'Configure catalogue metadata sheet and NMDS sections for publication.'
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => {
                        setMetadataStandard(opt.value)
                        setNmdsLockedBanner(false)
                      }}
                      className={`dhara-tab group flex flex-col gap-2 rounded-2xl px-4 py-3.5 text-left ${
                        selected
                          ? 'border-transparent bg-teal-deep text-cream'
                          : 'border-line bg-white text-ink hover:bg-sage hover:text-teal-deep'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-3">
                        <span className={`text-[14.5px] font-semibold tracking-tight ${selected ? 'text-cream' : 'text-ink group-hover:text-teal-deep'}`}>
                          {opt.label}
                        </span>
                        <span
                          className={`flex h-5 w-5 flex-none items-center justify-center rounded-full border transition-colors duration-[420ms] ${
                            selected
                              ? 'border-cream/40 bg-cream/20 text-cream'
                              : 'border-line bg-white text-transparent group-hover:border-teal/40 group-hover:bg-teal-deep group-hover:text-cream'
                          }`}
                          aria-hidden
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2.25} />
                        </span>
                      </div>
                      <span className={`text-[12.5px] leading-snug ${selected ? 'text-cream/80' : 'text-ink-soft group-hover:text-teal-deep/80'}`}>
                        {blurb}
                      </span>
                    </button>
                  )
                })}
              </div>
            </div>

            <div key={metadataStandard} className="dhara-tab-panel flex flex-col gap-[18px]">
            {metadataStandard === 'sdg' ? (
              <>
            <div className="flex flex-wrap gap-2" role="tablist" aria-label="SDG configuration area">
              <button
                type="button"
                role="tab"
                aria-selected
                className="h-8 rounded-full border border-transparent bg-teal-deep px-3.5 text-[12.5px] font-semibold text-cream"
              >
                SDG indicator fields
              </button>
            </div>
            <div className="flex flex-col gap-1.5">
              <div className="flex items-baseline justify-between gap-3">
                <div>
                  <div className="text-[13px] font-semibold text-ink">SDG indicator fields</div>
                  <div className="mt-0.5 text-[12.5px] text-ink-soft">
                    Select a section to configure which fields are required before catalogue push.
                  </div>
                </div>
                <div className="flex flex-none gap-2">
                  <button
                    type="button"
                    className={META_ALL_BTN_CLASS}
                    onClick={() => setSdgRequiredFields(buildDefaultSdgRequiredFields())}
                  >
                    All
                  </button>
                  <button
                    type="button"
                    className={META_NONE_BTN_CLASS}
                    onClick={() => setSdgRequiredFields(
                      Object.fromEntries(
                        Object.keys(buildDefaultSdgRequiredFields()).map((concept) => [concept, false]),
                      ),
                    )}
                  >
                    None
                  </button>
                </div>
              </div>
              <div className="flex flex-col overflow-hidden rounded-lg border border-line bg-white">
                {SDG_TOPICS.map((topic) => {
                  const sectionId = topic.code || topic.title
                  const items = topic.items || []
                  const requiredCount = items.filter((item) => Boolean(sdgRequiredFields[item.concept])).length
                  const allOn = items.length > 0 && requiredCount === items.length
                  const someOn = requiredCount > 0 && !allOn
                  const selected = selectedSdgSection === sectionId
                  return (
                    <div key={sectionId} className="border-b border-line last:border-b-0">
                      <div
                        className={`flex items-center gap-3 px-4 py-2.5 ${
                          selected ? 'bg-sage/40' : 'bg-white hover:bg-sage/20'
                        }`}
                      >
                        <input
                          type="checkbox"
                          className="h-[15px] w-[15px] flex-none accent-teal"
                          checked={allOn}
                          ref={(el) => {
                            if (el) el.indeterminate = someOn
                          }}
                          onChange={() => setSdgSectionFields(topic, !allOn)}
                          title={allOn ? 'Clear all fields in this section' : 'Require all fields in this section'}
                          aria-label={`Require all fields in ${topic.title}`}
                        />
                        <button
                          type="button"
                          className="flex min-w-0 flex-1 items-center gap-2 text-left"
                          onClick={() => setSelectedSdgSection((prev) => (
                            prev === sectionId ? null : sectionId
                          ))}
                          aria-expanded={selected}
                        >
                          <span className="min-w-0 flex-1 text-[13.5px] font-semibold text-ink">
                            {topic.title}
                            {topic.code ? (
                              <span className="ml-1.5 text-[12px] font-medium text-ink-soft">({topic.code})</span>
                            ) : null}
                          </span>
                          <span className="flex-none text-[12px] text-ink-soft">
                            {requiredCount}/{items.length} required
                          </span>
                        </button>
                      </div>
                      {selected && (
                        <div className="border-t border-line bg-mist/40 px-4 py-2.5">
                          <div className="mb-2 flex items-center justify-between gap-2">
                            <div className="text-[12px] text-ink-soft">
                              Fields in this section — toggle individually.
                            </div>
                            <div className="flex flex-none gap-2">
                              <button
                                type="button"
                                className={META_ALL_FIELDS_BTN_CLASS}
                                onClick={() => setSdgSectionFields(topic, true)}
                              >
                                All fields
                              </button>
                              <button
                                type="button"
                                className={META_NONE_FIELDS_BTN_CLASS}
                                onClick={() => setSdgSectionFields(topic, false)}
                              >
                                None
                              </button>
                            </div>
                          </div>
                          <div className="flex flex-col gap-1">
                            {items.map((item) => {
                              const checked = Boolean(sdgRequiredFields[item.concept])
                              return (
                                <label
                                  key={item.code || item.concept}
                                  className="flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 hover:bg-white"
                                >
                                  <input
                                    type="checkbox"
                                    className="h-[14px] w-[14px] flex-none accent-teal"
                                    checked={checked}
                                    onChange={() => setSdgRequiredFields((prev) => ({
                                      ...prev,
                                      [item.concept]: !prev[item.concept],
                                    }))}
                                  />
                                  <span className="min-w-0 flex-1 text-[13px] text-ink">
                                    {item.concept}
                                    {item.code ? (
                                      <span className="ml-1.5 text-[12px] text-ink-soft">({item.code})</span>
                                    ) : null}
                                  </span>
                                </label>
                              )
                            })}
                          </div>
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
              </>
            ) : (
              <>
            <div className="flex flex-wrap gap-2" role="tablist" aria-label="NMDS configuration area">
              {[
                { id: 'sheet', label: 'Catalogue Metadata fields' },
                { id: 'nmds', label: 'NMDS sections' },
              ].map((chip) => {
                const selected = nmdsConfigView === chip.id
                return (
                  <button
                    key={chip.id}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    className={`h-8 rounded-full border px-3.5 text-[12.5px] font-semibold transition-colors ${
                      selected
                        ? 'border-transparent bg-teal-deep text-cream'
                        : 'border-line bg-white text-ink-soft hover:border-teal/40 hover:bg-sage hover:text-teal-deep'
                    }`}
                    onClick={() => {
                      setNmdsConfigView(chip.id)
                      setSelectedMetadataSection(null)
                      setSelectedNmdsSection(null)
                      if (chip.id !== 'nmds') setNmdsLockedBanner(false)
                    }}
                  >
                    {chip.label}
                  </button>
                )
              })}
            </div>

            {nmdsConfigView === 'sheet' ? (
            <div className="flex flex-col gap-1.5">
              <div className="flex items-baseline justify-between gap-3">
                <div>
                  <div className="text-[13px] font-semibold text-ink">Metadata sheet fields</div>
                  <div className="mt-0.5 text-[12.5px] text-ink-soft">
                    Select a section to configure which catalogue fields are required on submission.
                  </div>
                </div>
                <div className="flex flex-none gap-2">
                  <button
                    type="button"
                    className={META_ALL_BTN_CLASS}
                    onClick={() => setExtraRequiredFields(
                      Object.fromEntries(ALL_METADATA_SHEET_FIELDS.map((f) => [f.key, true])),
                    )}
                  >
                    All
                  </button>
                  <button
                    type="button"
                    className={META_NONE_BTN_CLASS}
                    onClick={() => setExtraRequiredFields(
                      Object.fromEntries(ALL_METADATA_SHEET_FIELDS.map((f) => [f.key, false])),
                    )}
                  >
                    None
                  </button>
                </div>
              </div>
              <div className="flex flex-col overflow-hidden rounded-lg border border-line bg-white">
                {METADATA_SHEET_SECTIONS.map((section) => {
                  const items = section.items || []
                  const requiredCount = items.filter((item) => Boolean(extraRequiredFields[item.key])).length
                  const allOn = items.length > 0 && requiredCount === items.length
                  const someOn = requiredCount > 0 && !allOn
                  const selected = selectedMetadataSection === section.id
                  return (
                    <div key={section.id} className="border-b border-line last:border-b-0">
                      <div
                        className={`flex items-center gap-3 px-4 py-2.5 ${
                          selected ? 'bg-sage/40' : 'bg-white hover:bg-sage/20'
                        }`}
                      >
                        <input
                          type="checkbox"
                          className="h-[15px] w-[15px] flex-none accent-teal"
                          checked={allOn}
                          ref={(el) => {
                            if (el) el.indeterminate = someOn
                          }}
                          onChange={() => setMetadataSectionFields(section, !allOn)}
                          title={allOn ? 'Clear all fields in this section' : 'Require all fields in this section'}
                          aria-label={`Require all fields in ${section.title}`}
                        />
                        <button
                          type="button"
                          className="flex min-w-0 flex-1 items-center gap-2 text-left"
                          onClick={() => setSelectedMetadataSection((prev) => (
                            prev === section.id ? null : section.id
                          ))}
                          aria-expanded={selected}
                        >
                          <span className="min-w-0 flex-1 text-[13.5px] font-semibold text-ink">
                            {section.title}
                          </span>
                          <span className="flex-none text-[12px] text-ink-soft">
                            {requiredCount}/{items.length} required
                          </span>
                        </button>
                      </div>
                      {selected && (
                        <div className="border-t border-line bg-mist/40 px-4 py-2.5">
                          <div className="mb-2 flex items-center justify-between gap-2">
                            <div className="text-[12px] text-ink-soft">
                              Fields in this section — toggle individually.
                            </div>
                            <div className="flex flex-none gap-2">
                              <button
                                type="button"
                                className={META_ALL_FIELDS_BTN_CLASS}
                                onClick={() => setMetadataSectionFields(section, true)}
                              >
                                All fields
                              </button>
                              <button
                                type="button"
                                className={META_NONE_FIELDS_BTN_CLASS}
                                onClick={() => setMetadataSectionFields(section, false)}
                              >
                                None
                              </button>
                            </div>
                          </div>
                          <div className="flex flex-col gap-1">
                            {items.map((item) => {
                              const checked = Boolean(extraRequiredFields[item.key])
                              return (
                                <label
                                  key={item.key}
                                  className="flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 hover:bg-white"
                                >
                                  <input
                                    type="checkbox"
                                    className="h-[14px] w-[14px] flex-none accent-teal"
                                    checked={checked}
                                    onChange={() => setExtraRequiredFields((prev) => ({
                                      ...prev,
                                      [item.key]: !prev[item.key],
                                    }))}
                                  />
                                  <span className="min-w-0 flex-1 text-[13px] text-ink">
                                    {item.label}
                                  </span>
                                </label>
                              )
                            })}
                          </div>
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
            ) : (
            <div className="flex flex-col gap-1.5">
              {nmdsLockedBanner ? (
                <div
                  className="flex items-start gap-3 rounded-lg border border-yellow bg-[#fff8e8] px-3.5 py-2.5 text-[13px] text-ink"
                  role="alert"
                >
                  <span className="min-w-0 flex-1">
                    The selected field is mandatory as per{' '}
                    <a
                      href={NMDS_2_PDF_URL}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-semibold text-teal-deep underline underline-offset-2 hover:text-teal"
                    >
                      National Metadata Structure 2.0
                    </a>
                  </span>
                  <button
                    type="button"
                    className="flex h-6 w-6 flex-none items-center justify-center rounded text-ink-soft hover:text-ink"
                    onClick={() => setNmdsLockedBanner(false)}
                    aria-label="Dismiss"
                  >
                    <X className="h-4 w-4" strokeWidth={1.75} />
                  </button>
                </div>
              ) : null}
              <div className="flex items-baseline justify-between gap-3">
                <div>
                  <div className="text-[13px] font-semibold text-ink">NMDS sections</div>
                  <div className="mt-0.5 text-[12.5px] text-ink-soft">
                    Select a section to configure which fields are required before catalogue push.
                  </div>
                </div>
                <div className="flex flex-none gap-2">
                  <button
                    type="button"
                    className={META_ALL_BTN_CLASS}
                    onClick={() => setNmdsRequiredFieldsLocked(buildDefaultNmdsRequiredFields())}
                  >
                    All
                  </button>
                  <button
                    type="button"
                    className={META_NONE_BTN_CLASS}
                    onClick={() => setNmdsRequiredFieldsLocked(
                      Object.fromEntries(
                        Object.keys(buildDefaultNmdsRequiredFields()).map((concept) => [concept, false]),
                      ),
                    )}
                  >
                    None
                  </button>
                </div>
              </div>
              <div className="flex flex-col overflow-hidden rounded-lg border border-line bg-white">
                {NMDS_TOPICS.map((topic) => {
                  const items = topic.items || []
                  const requiredCount = items.filter((item) => Boolean(nmdsRequiredFields[item.concept]) || isNmdsMandatoryItem(item.item_no)).length
                  const allOn = items.length > 0 && requiredCount === items.length
                  const someOn = requiredCount > 0 && !allOn
                  const selected = String(selectedNmdsSection) === String(topic.item_no)
                  const sectionLocked = items.length > 0 && items.every((item) => isNmdsMandatoryItem(item.item_no))
                  return (
                    <div key={topic.item_no} className="border-b border-line last:border-b-0">
                      <div
                        className={`flex items-center gap-3 px-4 py-2.5 ${
                          selected ? 'bg-sage/40' : 'bg-white hover:bg-sage/20'
                        }`}
                      >
                        <input
                          type="checkbox"
                          className={`h-[15px] w-[15px] flex-none accent-teal ${sectionLocked ? 'cursor-not-allowed' : ''}`}
                          checked={sectionLocked ? true : allOn}
                          ref={(el) => {
                            if (el) el.indeterminate = sectionLocked ? false : someOn
                          }}
                          onClick={(e) => {
                            if (!sectionLocked) return
                            e.preventDefault()
                            showNmdsLockedFieldBanner()
                          }}
                          onChange={() => {
                            if (sectionLocked) return
                            setNmdsSectionFields(topic, !allOn)
                          }}
                          title={sectionLocked
                            ? NMDS_LOCKED_FIELD_MESSAGE
                            : (allOn ? 'Clear all fields in this section' : 'Require all fields in this section')}
                          aria-label={`Require all fields in ${topic.title}`}
                          aria-disabled={sectionLocked}
                        />
                        <button
                          type="button"
                          className="flex min-w-0 flex-1 items-center gap-2 text-left"
                          onClick={() => setSelectedNmdsSection((prev) => (
                            String(prev) === String(topic.item_no) ? null : topic.item_no
                          ))}
                          aria-expanded={selected}
                        >
                          <span className="min-w-0 flex-1 text-[13.5px] font-semibold text-ink">
                            <span className="mr-1.5 tabular-nums text-ink-soft">{topic.item_no}.</span>
                            {topic.title}
                          </span>
                          <span className="flex-none text-[12px] text-ink-soft">
                            {requiredCount}/{items.length} required
                          </span>
                        </button>
                      </div>
                      {selected && (
                        <div className="border-t border-line bg-mist/40 px-4 py-2.5">
                          <div className="mb-2 flex items-center justify-between gap-2">
                            <div className="text-[12px] text-ink-soft">
                              Fields in this section — toggle individually.
                            </div>
                            <div className="flex flex-none gap-2">
                              <button
                                type="button"
                                className={META_ALL_FIELDS_BTN_CLASS}
                                onClick={() => setNmdsSectionFields(topic, true)}
                              >
                                All fields
                              </button>
                              <button
                                type="button"
                                className={META_NONE_FIELDS_BTN_CLASS}
                                onClick={() => setNmdsSectionFields(topic, false)}
                              >
                                None
                              </button>
                            </div>
                          </div>
                          <div className="flex flex-col gap-1">
                            {items.map((item) => {
                              const locked = isNmdsMandatoryItem(item.item_no)
                              const checked = locked || Boolean(nmdsRequiredFields[item.concept])
                              return (
                                <label
                                  key={item.item_no || item.concept}
                                  className={`flex items-center gap-2.5 rounded-md px-2 py-1.5 hover:bg-white ${
                                    locked ? 'cursor-not-allowed' : 'cursor-pointer'
                                  }`}
                                  onClick={(e) => {
                                    if (!locked) return
                                    e.preventDefault()
                                    showNmdsLockedFieldBanner()
                                  }}
                                >
                                  <input
                                    type="checkbox"
                                    className={`h-[14px] w-[14px] flex-none accent-teal ${locked ? 'cursor-not-allowed' : ''}`}
                                    checked={checked}
                                    readOnly={locked}
                                    aria-disabled={locked}
                                    onClick={(e) => {
                                      if (!locked) return
                                      e.preventDefault()
                                      e.stopPropagation()
                                      showNmdsLockedFieldBanner()
                                    }}
                                    onChange={() => {
                                      if (locked) {
                                        showNmdsLockedFieldBanner()
                                        return
                                      }
                                      setNmdsRequiredFieldsLocked((prev) => ({
                                        ...prev,
                                        [item.concept]: !prev[item.concept],
                                      }))
                                    }}
                                  />
                                  <span className="min-w-0 flex-1 text-[13px] text-ink">
                                    <span className="mr-1.5 tabular-nums text-ink-soft">{item.item_no}</span>
                                    {item.concept}
                                  </span>
                                </label>
                              )
                            })}
                          </div>
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
            )}
              </>
            )}
            </div>
            <div className="flex items-center gap-3.5">
              <Button disabled={!metadataConfigDirty} onClick={saveMetadataConfig}>Save configuration</Button>
              <span className={metadataConfigDirty ? statusToneClass.warn : statusToneClass.ok}>
                {metadataConfigDirty ? 'Unsaved changes' : 'Configuration saved'}
              </span>
            </div>
          </>
        )}

        {activeTab === 'classification' && (
          <>
            <div className="-mt-2.5 text-sm text-ink-soft">
              NCO 2015, NIC 2008, NIC 2025, and LGD codes are all pre-configured from the backend.
              In Classify, pick which standard to use per column when suggesting codes. You can
              still upload more CSVs below.
            </div>

            <div className="flex flex-col overflow-hidden rounded-lg border border-line bg-white">
              {standardsLoading && standards.length === 0 && (
                <div className="px-4 py-3.5 text-[13px] text-ink-soft">Loading standards…</div>
              )}
              {!standardsLoading && standards.length === 0 && !pendingFile && (
                <div className="px-4 py-3.5 text-[13px] text-ink-soft">
                  No classification standards yet. Upload a CSV to enable occupation matching.
                </div>
              )}
              {standards.map((s) => {
                const bundled = String(s.uploaded_by || '') === 'system'
                // Bundled NCO/NIC are all configured and available; Classify picks per column.
                // Do not surface activation_blocked / source-count validation to stewards.
                const configured = bundled || Boolean(s.is_selected)
                return (
                  <div
                    key={s.id}
                    className={`flex items-start gap-3 border-b border-line px-4 py-3.5 last:border-b-0 ${
                      configured ? 'bg-sage/40' : 'bg-white'
                    }`}
                  >
                    {bundled ? (
                      <span
                        className="mt-0.5 flex h-5 w-5 flex-none items-center justify-center rounded-full border border-transparent bg-green text-white"
                        aria-hidden
                        title="Pre-configured"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2.25} />
                      </span>
                    ) : (
                      <button
                        type="button"
                        className={`mt-0.5 flex h-5 w-5 flex-none items-center justify-center rounded-full border transition-colors disabled:cursor-default ${
                          configured
                            ? 'border-transparent bg-green text-white'
                            : 'border-line bg-white text-transparent hover:border-teal'
                        }`}
                        aria-pressed={configured}
                        aria-label={configured ? `${s.name} available` : `Enable ${s.name}`}
                        disabled={standardsBusy || configured}
                        onClick={() => selectStandard(s.id)}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2.25} />
                      </button>
                    )}
                    <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                      <div className="text-[15px] font-semibold text-ink">{s.name}</div>
                      <div className="text-[13px] text-ink-soft">
                        {bundled
                          ? 'Pre-configured — available in Classify. '
                          : configured
                            ? 'Available for Classify. '
                            : 'Click the check to enable for Classify. '}
                        {(s.row_count ?? 0).toLocaleString()} codes
                        {s.uploaded_by !== 'system' && s.original_filename
                          ? ` · ${s.original_filename}`
                          : ''}
                      </div>
                    </div>
                    {!bundled && (
                      <button
                        type="button"
                        className="flex-none rounded-md border border-line px-2.5 py-1 text-xs font-semibold text-ink-soft transition-colors hover:border-coral hover:text-coral disabled:opacity-45"
                        disabled={standardsBusy}
                        onClick={() => removeStandard(s.id)}
                      >
                        Remove
                      </button>
                    )}
                  </div>
                )
              })}

              {referenceStandards.map((s) => (
                <div
                  key={s.id}
                  className="flex items-start gap-3 border-b border-line bg-sage/40 px-4 py-3.5 last:border-b-0"
                >
                  <span
                    className="mt-0.5 flex h-5 w-5 flex-none items-center justify-center rounded-full border border-transparent bg-green text-white"
                    aria-hidden
                    title="Pre-configured"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2.25} />
                  </span>
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <div className="text-[15px] font-semibold text-ink">{s.name}</div>
                    <div className="text-[13px] text-ink-soft">
                      Pre-configured — available in Classify.
                      {s.row_count != null ? ` ${(s.row_count ?? 0).toLocaleString()} codes` : ''}
                    </div>
                  </div>
                </div>
              ))}

              {pendingFile && (
                <div className="flex cursor-default select-text items-start gap-3 border-b border-line bg-[#fffaf1] px-4 py-3.5 last:border-b-0">
                  <Clock className="mt-0.5 h-4 w-4 flex-none text-yellow" strokeWidth={1.75} />
                  <div className="flex flex-1 flex-col gap-0.5">
                    <div className="text-[15px] font-semibold text-ink">{pendingName || pendingFile.name}</div>
                    <div className="text-[13px] text-ink-soft">
                      Not yet saved — name it below and click &quot;Save configuration&quot; to load into Postgres.
                    </div>
                  </div>
                </div>
              )}
            </div>

            {addingStandard || pendingFile ? (
              <div className="flex flex-col gap-3 rounded-lg border border-line bg-white px-4 py-3.5">
                <div className="text-[13px] font-semibold text-ink">New classification standard</div>
                <div className="flex flex-col gap-1.5">
                  <label className={fieldLabelClass}>Name</label>
                  <input
                    className={inputClass}
                    type="text"
                    value={pendingName}
                    onChange={(e) => setPendingName(e.target.value)}
                    placeholder="e.g. National Classification of Occupations (NCO 2015)"
                  />
                </div>
                <div className="flex flex-col gap-1.5">
                  <label className={fieldLabelClass}>Upload file</label>
                  <FileUpload
                    compact
                    accept=".csv,text/csv"
                    extensionRegex={/\.csv$/i}
                    label="Drop your file here"
                    hint="CSV — drag and drop or browse"
                    selectedName={pendingFile?.name}
                    loading={standardsBusy}
                    onUpload={(file) => {
                      setPendingFile(file)
                      setPendingName((prev) => prev.trim() || defaultNameFromFile(file))
                    }}
                  />
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <Button disabled={!pendingDirty || standardsBusy} onClick={saveClassificationStandard}>
                    {standardsBusy ? 'Saving…' : 'Save configuration'}
                  </Button>
                  <button
                    type="button"
                    className="text-[13px] font-semibold text-ink-soft hover:text-ink"
                    disabled={standardsBusy}
                    onClick={resetPendingUpload}
                  >
                    Cancel
                  </button>
                  <span className={pendingDirty ? statusToneClass.warn : statusToneClass.ok}>
                    {pendingDirty ? 'Unsaved changes' : 'Name the standard and upload a file'}
                  </span>
                </div>
              </div>
            ) : (
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  className="inline-flex h-10 cursor-pointer items-center rounded-lg border border-teal bg-white px-4 text-sm font-semibold text-teal transition-colors duration-200 hover:bg-sage"
                  onClick={() => setAddingStandard(true)}
                >
                  + Add classification standard
                </button>
                {!standardsLoading && standards.length > 0 && (
                  <span className={statusToneClass.ok}>
                    {standards.some((s) => s.is_selected) ? 'Active standard saved.' : 'Select a standard to use for Classify'}
                  </span>
                )}
              </div>
            )}

            {standardsError && (
              <div className="text-[13px] text-coral">{standardsError}</div>
            )}
          </>
        )}
        </div>
      </div>

      {typeof window !== 'undefined' && window.dharaDesktop?.isDesktop ? (
        <>
          <LicensesCard />
          <DesktopSupportCard fieldLabelClass={fieldLabelClass} />
        </>
      ) : null}

      <div className="flex flex-col gap-[18px] rounded-2xl border border-line/90 bg-surface p-6">
        <div className="text-[16px] font-semibold tracking-tight text-ink">User information</div>
        <div className="grid grid-cols-2 gap-4">
          <div className="flex flex-col gap-1.5">
            <label className={fieldLabelClass}>Name</label>
            <input className={inputClass} type="text" value={user.name} onChange={setUserField('name')} />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className={fieldLabelClass}>Role</label>
            <select className={inputClass} value={user.role} onChange={setUserField('role')}>
              {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>
          <div className="flex flex-col gap-1.5">
            <label className={fieldLabelClass}>Email</label>
            <input className={inputClass} type="email" value={user.email} onChange={setUserField('email')} />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className={fieldLabelClass}>Department</label>
            <input className={inputClass} type="text" value={user.dept} onChange={setUserField('dept')} />
          </div>
        </div>
      </div>
    </div>
  )
}
