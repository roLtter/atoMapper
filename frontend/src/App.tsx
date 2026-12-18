import { useEffect, useState } from 'react'
import { ArrowRight, Atom, Box, Cloud, FileCheck2, Hand, KeyRound, LoaderCircle, UploadCloud } from 'lucide-react'
import reactionProfile from './assets/reaction-profile.svg'
import { MoleculePair } from './MoleculeViewer'
import { ReportView, type MappingReport } from './ReportView'

type Mode = 'cloud' | 'manual'
type ManualStep = 'prep' | 'import'

type Job = {
  job_id: string
  status: string
  step: string
  kind?: string
  error?: string
}

const CLOUD_FILES = [
  'reactant_mapped.xyz',
  'product_mapped.xyz',
  'mapping.json',
  'report.md',
] as const

const PREP_FILES = ['reactant_norm.xyz', 'product_norm.xyz', 'prompt.txt', 'report.md'] as const

function pickFile(files: FileList | null, ext: RegExp): File | null {
  if (!files?.length) return null
  const list = Array.from(files)
  return list.find((f) => ext.test(f.name)) ?? list[0] ?? null
}

async function downloadNamed(jobId: string, name: string) {
  const res = await fetch(`/api/jobs/${jobId}/files/${name}`)
  if (!res.ok) return
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

export default function App() {
  const [mode, setMode] = useState<Mode>('cloud')
  const [manualStep, setManualStep] = useState<ManualStep>('prep')
  const [reactant, setReactant] = useState<File | null>(null)
  const [product, setProduct] = useState<File | null>(null)
  const [mappedReactant, setMappedReactant] = useState<File | null>(null)
  const [mappedProduct, setMappedProduct] = useState<File | null>(null)
  const [mappingJson, setMappingJson] = useState<File | null>(null)
  const [preparedId, setPreparedId] = useState<string | null>(null)
  const [mappingReport, setMappingReport] = useState<MappingReport | null>(null)
  const [originals, setOriginals] = useState<[string, string]>(['', ''])
  const [previewOriginal, setPreviewOriginal] = useState(false)
  const [overlay, setOverlay] = useState(false)
  const [independentViews, setIndependentViews] = useState(false)
  const [jobId, setJobId] = useState<string | null>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [report, setReport] = useState('')
  const [reactantXyz, setReactantXyz] = useState('')
  const [productXyz, setProductXyz] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [apiKey, setApiKey] = useState('')

  const canUploadPair = !!reactant && !!product && !busy
  const canCloud = canUploadPair && !!apiKey.trim()
  const canImport = !!mappingJson && !!mappedReactant && !!mappedProduct && !busy
  const done = job?.status === 'done' && !!jobId
  const isPrepJob = job?.kind === 'normalize'
  const showMappedView = done && !isPrepJob && !!reactantXyz && !!productXyz

  useEffect(() => {
    if (!jobId) return
    let stop = false
    const tick = async () => {
      try {
        const res = await fetch(`/api/jobs/${jobId}`)
        if (!res.ok) throw new Error(await res.text())
        const data = (await res.json()) as Job
        if (stop) return
        setJob(data)
        if (data.status === 'done') {
          const readFile = async (name: string) => {
            const file = await fetch('/api/jobs/' + jobId + '/files/' + name)
            if (!file.ok) throw new Error(await file.text())
            return file.text()
          }
          if (data.kind === 'normalize') {
            const content = await readFile('report.md')
            if (stop) return
            setReport(content)
            setPreparedId(jobId)
          } else {
            const [content, rXyz, pXyz, metrics, originalR, originalP] = await Promise.all([
              readFile('report.md'), readFile('reactant_mapped.xyz'), readFile('product_mapped.xyz'),
              readFile('mapping.json'), readFile('reactant_original.xyz'), readFile('product_original.xyz'),
            ])
            if (stop) return
            setReport(content)
            setReactantXyz(rXyz)
            setProductXyz(pXyz)
            setMappingReport(JSON.parse(metrics) as MappingReport)
            setOriginals([originalR, originalP])
          }
          setBusy(false)
          return
        }
        if (data.status === 'cancelled') {
          setBusy(false)
          return
        }
        if (data.status === 'failed') {
          setError(data.error || 'ошибка задачи')
          setBusy(false)
          return
        }
        window.setTimeout(tick, 1000)
      } catch (e) {
        if (!stop) {
          setError(e instanceof Error ? e.message : String(e))
          setBusy(false)
        }
      }
    }
    tick()
    return () => {
      stop = true
    }
  }, [jobId])

  function resetResult() {
    setBusy(true)
    setError('')
    setReport('')
    setMappingReport(null)
    setPreviewOriginal(false)
    setOverlay(false)
    setIndependentViews(false)
    setReactantXyz('')
    setProductXyz('')
    setJob(null)
    setJobId(null)
  }

  async function postJob(url: string, body: FormData) {
    resetResult()
    try {
      const res = await fetch(url, { method: 'POST', body })
      const data = await res.json()
      if (!res.ok) throw new Error(data.error || res.statusText)
      setJobId(data.job_id)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  async function onCloudSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!canCloud || !reactant || !product) return
    const body = new FormData()
    body.append('reactant', reactant)
    body.append('product', product)
    body.append('api_key', apiKey.trim())
    await postJob('/api/jobs', body)
  }

  function changePreparedInput(setFile: (value: File | null) => void, file: File | null) {
    if (busy) return
    setPreparedId(null)
    setMappedReactant(null)
    setMappedProduct(null)
    setMappingJson(null)
    if (isPrepJob) {
      resetResult()
      setBusy(false)
    }
    setFile(file)
  }

  async function onPrepSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!reactant || !product) return
    const body = new FormData()
    body.append('reactant', reactant)
    body.append('product', product)
    setPreparedId(null)
    setMappedReactant(null)
    setMappedProduct(null)
    setMappingJson(null)
    await postJob('/api/jobs/normalize', body)
  }

  async function onImportSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!canImport || !mappedReactant || !mappedProduct || !mappingJson) return
    const body = new FormData()
    body.append('reactant', mappedReactant)
    body.append('product', mappedProduct)
    body.append('mapping', mappingJson)
    await postJob('/api/jobs/from-mapping', body)
  }

  async function downloadCloud() {
    if (!jobId) return
    for (const name of ['reactant_mapped.xyz', 'product_mapped.xyz'] as const) {
      await downloadNamed(jobId, name)
      await new Promise((r) => setTimeout(r, 150))
    }
  }

  async function downloadPrep() {
    if (!preparedId) return
    for (const name of ['reactant_norm.xyz', 'product_norm.xyz', 'prompt.txt'] as const) {
      await downloadNamed(preparedId, name)
      await new Promise((r) => setTimeout(r, 150))
    }
  }

  const statusLabel =
    job?.status === 'cancelled' ? 'отменено' : job?.status === 'done'
      ? 'готово'
      : job?.status === 'failed'
        ? 'ошибка'
        : job?.status === 'running'
          ? 'считается'
          : job?.status ?? ''

  return (
    <>
      <header className="topbar">
        <div className="page-width topbar-inner">
          <div className="brand"><Atom aria-hidden="true" />atoMapper</div>
          <p>Инструмент для подготовки расчётов NEB</p>
        </div>
      </header>

      <main className="page-width workspace">
        <section className="hero" aria-labelledby="page-title">
          <h1 id="page-title">Сопоставление атомов<br className="hero-break" /> и подготовка структур для NEB</h1>
          <img className="hero-illustration" src={reactionProfile} alt="" width={680} height={248} />
        </section>

        <section className="workbench" aria-label="Подготовка структур">
          <nav className="mode-grid" aria-label="Режим сопоставления">
            <ModeCard
              active={mode === 'cloud'}
              title="Облако (polza.ai)"
              text="Сопоставление атомов через API."
              icon={Cloud}
              onClick={() => {
                setMode('cloud')
                setError('')
              }}
            />
            <ModeCard
              active={mode === 'manual'}
              title="Ручной режим"
              text="Подготовка и импорт файлов из GPT."
              icon={Hand}
              onClick={() => {
                setMode('manual')
                setError('')
              }}
            />
          </nav>

          {mode === 'cloud' ? (
            <form key="cloud" onSubmit={onCloudSubmit} className="work-form cloud-form">
              <div className="upload-grid">
                <Dropzone label="Реагент" file={reactant} onFile={(file) => changePreparedInput(setReactant, file)} accept="xyz" />
                <Dropzone label="Продукт" file={product} onFile={(file) => changePreparedInput(setProduct, file)} accept="xyz" />
              </div>
              <label className="key-field">
                <span>Личный API-ключ Polza</span>
                <span className="key-control">
                  <KeyRound aria-hidden="true" />
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    autoComplete="off"
                    spellCheck={false}
                    required
                    className="key-input"
                  />
                </span>
              </label>
              <SubmitButton disabled={!canCloud} busy={busy} label="Сопоставить через polza.ai" busyLabel="Считаем…" icon={Cloud} />
            </form>
          ) : (
            <>
              <nav className="stepper" aria-label="Этапы ручного режима">
                <StepChip active={manualStep === 'prep'} number={1} label="Подготовка" onClick={() => setManualStep('prep')} />
                <span className="stepper-line" aria-hidden="true" />
                <StepChip active={manualStep === 'import'} number={2} label="Импорт ответа" onClick={() => setManualStep('import')} />
              </nav>

              {manualStep === 'prep' ? (
                <form key="prepare" onSubmit={onPrepSubmit} className="work-form">
                  <p className="form-note">Загрузите исходную пару XYZ, чтобы скачать нормализованные структуры и промпт для GPT.</p>
                  <div className="upload-grid">
                    <Dropzone label="Реагент" file={reactant} onFile={(file) => changePreparedInput(setReactant, file)} accept="xyz" />
                    <Dropzone label="Продукт" file={product} onFile={(file) => changePreparedInput(setProduct, file)} accept="xyz" />
                  </div>
                  <SubmitButton disabled={!canUploadPair} busy={busy} label="Нормализовать и выдать промпт" busyLabel="Готовим…" icon={Atom} />
                </form>
              ) : (
                <form key="import" onSubmit={onImportSubmit} className="work-form">
                  <p className="form-note">Загрузите три файла, которые вернул GPT. atoMapper проверит соответствие атомов и совместит структуры.</p>
                  <div className="upload-grid upload-grid-import">
                    <Dropzone label="Структура реагента из GPT" file={mappedReactant} onFile={setMappedReactant} accept="xyz" />
                    <Dropzone label="Переставленная структура продукта из GPT" file={mappedProduct} onFile={setMappedProduct} accept="xyz" />
                    <Dropzone label="Соответствие атомов из GPT" file={mappingJson} onFile={setMappingJson} accept="json" />
                  </div>
                  <SubmitButton disabled={!canImport} busy={busy} label="Построить отчёт и 3D" busyLabel="Собираем отчёт…" icon={Box} />
                </form>
              )}
            </>
          )}
        </section>

        {(job || error) && (
          <section className="surface space-y-4">
            <div className="section-heading">
              <h2 className="section-title">Статус задачи</h2>
              {job && <span className="job-state" role="status" data-state={job.status}>{statusLabel}</span>}
            </div>
            {job && <p className="break-all font-mono text-xs text-muted">{job.job_id}</p>}
            {job?.status === 'running' && jobId && (
              <button type="button" className="action"
                onClick={async () => {
                  try {
                    const response = await fetch('/api/jobs/' + jobId + '/cancel', { method: 'POST' })
                    if (!response.ok && response.status !== 409) throw new Error(await response.text())
                  } catch (e) {
                    setError(e instanceof Error ? e.message : String(e))
                  }
                }}>
                Отменить
              </button>
            )}
            {error && <p className="text-sm text-danger">{error}</p>}
            {done && !isPrepJob && mode === 'cloud' && (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={downloadCloud}
                  className="action action-primary"
                >
                  Скачать готовые файлы
                </button>
                {CLOUD_FILES.filter((n) => n === 'mapping.json' || n === 'report.md').map((name) => (
                  <a
                    key={name}
                    className="action"
                    href={`/api/jobs/${jobId}/files/${name}`}
                    download
                  >
                    {name}
                  </a>
                ))}
              </div>
            )}
            {preparedId && mode === 'manual' && manualStep === 'prep' && (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={downloadPrep}
                  className="action action-primary"
                >
                  Скачать структуры и промпт
                </button>
                {PREP_FILES.map((name) => (
                  <a
                    key={name}
                    className="action"
                    href={`/api/jobs/${preparedId}/files/${name}`}
                    download
                  >
                    {name}
                  </a>
                ))}
                <button
                  type="button"
                  onClick={() => setManualStep('import')}
                  className="action"
                >
                  Импортировать ответ →
                </button>
              </div>
            )}
            {done && !isPrepJob && mode === 'manual' && (
              <div className="flex flex-wrap items-center gap-2">
                {CLOUD_FILES.map((name) => (
                  <a
                    key={name}
                    className="action"
                    href={`/api/jobs/${jobId}/files/${name}`}
                    download
                  >
                    {name}
                  </a>
                ))}
              </div>
            )}
          </section>
        )}

        {showMappedView && (
          <section className="surface space-y-5">
            <div className="section-heading">
              <h2 className="section-title">Согласованные структуры</h2>
              <div className="view-options" aria-label="Настройки 3D">
                <label>
                  <input type="checkbox" checked={previewOriginal} onChange={(e) => setPreviewOriginal(e.target.checked)} />
                  Исходные координаты
                </label>
                <label>
                  <input type="checkbox" checked={overlay} onChange={(e) => setOverlay(e.target.checked)} />
                  Наложение продукта
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={independentViews && !overlay}
                    disabled={overlay}
                    onChange={(e) => setIndependentViews(e.target.checked)}
                  />
                  Раздельный просмотр
                </label>
              </div>
            </div>
            <MoleculePair
              reactant={previewOriginal ? originals[0] : reactantXyz}
              product={previewOriginal ? originals[1] : productXyz}
              overlay={overlay}
              independent={independentViews}
              productMapping={previewOriginal ? mappingReport?.mapping : undefined}
            />
          </section>
        )}

        {report && !isPrepJob && (
          <ReportView
            report={report}
            mapping={mappingReport}
            onSelect={(index) => {
              if (jobId && !busy) void postJob('/api/jobs/' + jobId + '/candidates/' + index, new FormData())
            }}
          />
        )}
        {report && isPrepJob && (
          <section className="surface">
            <h2 className="section-title">Подготовка</h2>
            <p className="mt-2 text-sm text-muted">
              Файлы нормализованы. Скачайте их вместе с промптом и отправьте в свой чат.
            </p>
            <pre className="mt-4 technical-log">
              {report}
            </pre>
          </section>
        )}
      </main>
    </>
  )
}

function ModeCard({ active, title, text, icon: Icon, onClick }: {
  active: boolean
  title: string
  text: string
  icon: typeof Cloud
  onClick: () => void
}) {
  return (
    <button type="button" onClick={onClick} aria-pressed={active} className="mode-card">
      <span className="mode-icon"><Icon aria-hidden="true" /></span>
      <span className="mode-copy">
        <span className="mode-title">{title}</span>
        <span className="mode-description">{text}</span>
      </span>
    </button>
  )
}

function StepChip({ active, number, label, onClick }: {
  active: boolean
  number: number
  label: string
  onClick: () => void
}) {
  return (
    <button type="button" onClick={onClick} aria-current={active ? 'step' : undefined} className="step-chip">
      <span className="step-number">{number}</span>
      <span>{label}</span>
    </button>
  )
}

function SubmitButton({ disabled, busy, label, busyLabel, icon: Icon }: {
  disabled: boolean
  busy: boolean
  label: string
  busyLabel: string
  icon: typeof Box
}) {
  return (
    <button type="submit" className="action action-primary submit-action" disabled={disabled} aria-busy={busy}>
      {busy ? <LoaderCircle className="submit-spinner" aria-hidden="true" /> : <Icon aria-hidden="true" />}
      <span>{busy ? busyLabel : label}</span>
      <ArrowRight className="submit-arrow" aria-hidden="true" />
    </button>
  )
}

function Dropzone({
  label,
  file,
  onFile,
  accept,
}: {
  label: string
  file: File | null
  onFile: (f: File | null) => void
  accept: 'xyz' | 'json'
}) {
  const [dragOver, setDragOver] = useState(false)
  const ext = accept === 'json' ? /\.json$/i : /\.xyz$/i
  const acceptAttr =
    accept === 'json' ? '.json,application/json,text/plain' : '.xyz,chemical/x-xyz,text/plain'
  const hint = 'Перетащите файл или нажмите, чтобы выбрать'
  const Icon = file ? FileCheck2 : UploadCloud

  return (
    <label
      className="dropzone"
      data-dragging={dragOver}
      data-filled={!!file}
      onDragEnter={(e) => {
        e.preventDefault()
        e.stopPropagation()
        setDragOver(true)
      }}
      onDragOver={(e) => {
        e.preventDefault()
        e.stopPropagation()
        setDragOver(true)
      }}
      onDragLeave={(e) => {
        e.preventDefault()
        e.stopPropagation()
        setDragOver(false)
      }}
      onDrop={(e) => {
        e.preventDefault()
        e.stopPropagation()
        setDragOver(false)
        onFile(pickFile(e.dataTransfer.files, ext))
      }}
    >
      <span className="dropzone-label">{label}</span>
      <Icon className="dropzone-icon" aria-hidden="true" />
      <span className="dropzone-hint">{file ? file.name : hint}</span>
      <input
        className="sr-only"
        type="file"
        aria-label={label}
        accept={acceptAttr}
        onChange={(e) => onFile(pickFile(e.target.files, ext))}
      />
    </label>
  )
}
