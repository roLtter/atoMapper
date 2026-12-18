import { useMemo, useState } from 'react'

type Metrics = {
  mapping: number[]
  alignment: { rmsd_heavy: number | null; rmsd_all: number; rmsd_H: number | null }
  broken_bonds: [number, number][]
  formed_bonds: [number, number][]
}

export type MappingReport = Metrics & {
  raw_metrics: Metrics
  validation_status: string
  ambiguous: boolean
  search_truncated: boolean
  warnings: string[]
  candidates: Metrics[]
}

function displayBonds(bonds: [number, number][]): string {
  return bonds.length ? bonds.map(([a, b]) => `(${a + 1}, ${b + 1})`).join(', ') : 'Нет'
}

const statusLabel: Record<string, string> = {
  valid: 'Базовые проверки пройдены',
  alternative_selected: 'Выбран альтернативный вариант',
  ambiguous: 'Неоднозначное соответствие',
  review_required: 'Требуется проверка',
}

function Comparison({ mapping, onSelect }: { mapping: MappingReport; onSelect: (index: number) => void }) {
  const format = (value: number | null) => value === null ? '—' : value.toFixed(4)
  const changes = mapping.mapping.filter((j, i) => j !== mapping.raw_metrics.mapping[i]).length
  return (
    <div className="report-comparison">
      <div className="section-heading">
        <h3>Сравнение соответствий</h3>
        <p className="text-sm text-muted">Изменено {changes} из {mapping.mapping.length} соответствий</p>
      </div>
      {(mapping.ambiguous || mapping.search_truncated) && (
        <p className="report-notice">
          {mapping.ambiguous && 'Есть геометрически близкие соответствия. '}
          {mapping.search_truncated && 'Достигнут предел поиска.'}
        </p>
      )}
      <div className="comparison-table">
        <table>
          <thead><tr><th>Вариант</th><th>RMSD тяжёлых, Å</th><th>RMSD всех, Å</th><th>Разрыв / образование</th></tr></thead>
          <tbody>
            {[
              { label: 'Предложение модели', metrics: mapping.raw_metrics },
              { label: 'Выбранный вариант', metrics: mapping },
            ].map(({ label, metrics }) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td>{format(metrics.alignment.rmsd_heavy)}</td>
                <td>{format(metrics.alignment.rmsd_all)}</td>
                <td>{metrics.broken_bonds.length} / {metrics.formed_bonds.length}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {mapping.candidates.length > 0 && (
        <details className="report-disclosure" open>
          <summary>Проверенные варианты в порядке предпочтения</summary>
          <ol className="candidate-list">
            {mapping.candidates.map((candidate, i) => {
              const selected = candidate.mapping.every((j, k) => mapping.mapping[k] === j)
              return (
                <li key={candidate.mapping.join(',')} data-selected={selected}>
                  <div className="candidate-heading">
                    <strong>Вариант {i + 1}</strong>
                    <button type="button" disabled={selected} className="action action-small" onClick={() => onSelect(i)}>
                      {selected ? 'Выбран' : 'Выбрать'}
                    </button>
                  </div>
                  <span className="candidate-metrics">
                    RMSD, Å · тяжёлые {format(candidate.alignment.rmsd_heavy)} · H {format(candidate.alignment.rmsd_H)} ·
                    общий {format(candidate.alignment.rmsd_all)} · связи {candidate.broken_bonds.length} / {candidate.formed_bonds.length}
                  </span>
                  <code>{candidate.mapping.join(', ')}</code>
                </li>
              )
            })}
          </ol>
        </details>
      )}
    </div>
  )
}

type Section = {
  key: string
  title: string
  lines: string[]
}

type Summary = {
  rmsd: string | null
  broken: string | null
  formed: string | null
  nAtoms: string | null
}

function parseSections(md: string): Section[] {
  const lines = md.split(/\r?\n/)
  const sections: Section[] = []
  let current: Section | null = null
  for (const raw of lines) {
    const line = raw.trimEnd()
    const h2 = /^##\s+(.+)/.exec(line)
    if (h2) {
      current = { key: h2[1].toLowerCase(), title: h2[1], lines: [] }
      sections.push(current)
      continue
    }
    if (!current) continue
    if (line.startsWith('# ')) continue
    if (line.trim() === '') continue
    current.lines.push(line.replace(/^\s*-\s*/, ''))
  }
  return sections
}

function extractSummary(sections: Section[]): Summary {
  const all = sections.flatMap((s) => s.lines)
  const find = (re: RegExp) => {
    for (const line of all) {
      const m = re.exec(line)
      if (m) return m[1] ?? m[0]
    }
    return null
  }
  return {
    rmsd: find(/rmsd=([0-9.]+)/i),
    broken: find(/broken=(\[[^\]]*\])/i),
    formed: find(/formed=(\[[^\]]*\])/i),
    nAtoms: find(/reactant atoms:\s*(\d+)/i),
  }
}

const SECTION_TITLE: Record<string, string> = {
  parse: 'Разбор',
  bonds: 'Связи',
  normalize: 'Нормализация',
  selection: 'Выбор соответствия',
  geometry: 'Геометрия',
}

function SectionCard({ section }: { section: Section }) {
  return (
    <details className="report-disclosure">
      <summary>{SECTION_TITLE[section.key] ?? section.title}</summary>
      <ul className="technical-log">
        {section.lines.map((line, i) => <li key={i}>{line}</li>)}
      </ul>
    </details>
  )
}

export function ReportView({ report, mapping, onSelect }: {
  report: string
  mapping: MappingReport | null
  onSelect: (index: number) => void
}) {
  const [copied, setCopied] = useState(false)
  const sections = useMemo(() => parseSections(report), [report])
  const summary = useMemo(() => extractSummary(sections), [sections])

  async function copyRaw() {
    await navigator.clipboard.writeText(report)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1600)
  }

  return (
    <section className="surface mapping-report">
      <header className="section-heading">
        <div>
          <h2 className="section-title">Отчёт сопоставления</h2>
          {mapping && <p className="report-status" data-status={mapping.validation_status}>{statusLabel[mapping.validation_status]}</p>}
        </div>
        <button type="button" onClick={copyRaw} className="action">
          {copied ? 'Скопировано' : 'Копировать отчёт'}
        </button>
      </header>

      <dl className="report-stats">
        <SummaryItem label="Атомы" value={summary.nAtoms ?? '—'} />
        <SummaryItem label="RMSD, Å" value={mapping?.alignment.rmsd_all.toFixed(4) ?? summary.rmsd ?? '—'} />
        <SummaryItem label="Разорванные связи" value={mapping ? displayBonds(mapping.broken_bonds) : summary.broken === '[]' || !summary.broken ? 'Нет' : summary.broken} />
        <SummaryItem label="Образованные связи" value={mapping ? displayBonds(mapping.formed_bonds) : summary.formed === '[]' || !summary.formed ? 'Нет' : summary.formed} />
      </dl>

      {mapping && <Comparison mapping={mapping} onSelect={onSelect} />}
      <div className="report-details">
        {sections.map((section) => <SectionCard key={section.key} section={section} />)}
      </div>
    </section>
  )
}

function SummaryItem({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  )
}
