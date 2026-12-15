import { useEffect, useState } from 'react'
import { request } from './api'
import { useModelName } from './model'
import type { Coverage, Evidence, Extraction } from './evidence-types'
import { BatchStrip, CoverageBar, Ledger, PageMap } from './ReportOverview'

export type Progress = { phase: string; step: number; steps: number; done: number; total: number | null }
export type ExtractionState = { has_extraction: boolean; outdated: boolean; progress: Progress | null }
export type EvidenceData = { extraction: Extraction | null; coverage: Coverage | null; state: ExtractionState | null; error: string }

/** Extraction, coverage and extraction status for one assessment, polled together. */
export function useEvidenceData(assessmentId: string | null, status: string, enabled: boolean): EvidenceData {
  const [data, setData] = useState<EvidenceData>({ extraction: null, coverage: null, state: null, error: '' })
  useEffect(() => {
    setData({ extraction: null, coverage: null, state: null, error: '' })
    if (!assessmentId || !enabled) return
    let disposed = false
    async function load() {
      try {
        const [extraction, coverage, state] = await Promise.all([
          request<Extraction | null>(`/assessments/${assessmentId}/extraction`),
          request<Coverage>(`/assessments/${assessmentId}/coverage`),
          request<ExtractionState>(`/assessments/${assessmentId}/extraction/status`),
        ])
        if (!disposed) setData({ extraction, coverage, state, error: '' })
      } catch (e) { if (!disposed) setData(d => ({ ...d, error: (e as Error).message })) }
    }
    void load()
    const timer = window.setInterval(() => void load(), 1800)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [assessmentId, status, enabled])
  return data
}

export function ProgressBanner({ progress }: { progress: Progress }) {
  const percent = progress.total ? Math.round(100 * progress.done / progress.total) : null
  return <div className="extract-notice running" role="status">
    <strong>Extracting the report: step {progress.step} of {progress.steps}, {progress.phase.toLowerCase()}</strong>
    <span>{progress.total ? `Page ${progress.done} of ${progress.total}.` : `${progress.done} pages read.`}{progress.step === 2 ? ' Pages finish in batches, so the count can pause for a few minutes.' : ''}</span>
    {percent !== null && <div className="progress"><div style={{ width: `${percent}%` }}/></div>}
  </div>
}

/** Extracted items as a selectable list; selecting one shows it in the PDF. */
export function EvidenceList({ items, selectedId, onSelect, empty }: { items: Evidence[]; selectedId?: string; onSelect: (e: Evidence) => void; empty: string }) {
  if (!items.length) return <p className="muted">{empty}</p>
  return <div className="evidence-results">{items.map(element => <button key={element.id} className={`evidence-entry ${element.id === selectedId ? 'selected' : ''}`} onClick={() => onSelect(element)}>
    <span className="entry-meta"><span className="kind">{element.kind}</span><span>p.{element.page}</span><span>{element.source}</span></span>
    <strong>{element.text.slice(0, 220)}</strong>{!element.bbox && <small>Location unavailable</small>}
  </button>)}</div>
}

/** Extraction summary with re-extract, used on the overview. */
export function ExtractionSummary({ assessmentId, data, status, onReextracted }: { assessmentId: string; data: EvidenceData; status: string; onReextracted: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { extraction, state } = data
  async function reextract() {
    setBusy(true); setError('')
    try { await request(`/assessments/${assessmentId}/extractions`, { method: 'POST' }); onReextracted() }
    catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  const gaps = extraction ? extraction.pages.filter(p => !['successful', 'blank'].includes(p.status)).length : 0
  return <section className="panel">
    <div className="panel-head"><h3>Report extraction</h3>{extraction && <button className="secondary small-button" disabled={status === 'running' || busy} onClick={() => void reextract()} title="Read the PDF again from scratch. The current extraction is kept as an older version.">Re-extract document</button>}</div>
    {state?.progress && <ProgressBanner progress={state.progress}/>}
    {!state?.progress && state?.outdated && status !== 'running' && <div className="extract-notice outdated"><strong>This extraction was made with older settings.</strong><span>The extractor has been improved since. Re-extract to apply the changes; it takes a few minutes per 100 pages.</span><button disabled={busy} onClick={() => void reextract()}>Re-extract now</button></div>}
    {!extraction ? (!state?.progress && <p className="muted">Not extracted yet. Run the workflow to read the text, tables and their positions from the PDF.</p>) : <>
      <dl className="facts">
        <div><dt>Result</dt><dd><span className={`status ${extraction.status}`}>{extraction.status}</span></dd></div>
        <div><dt>Pages</dt><dd>{extraction.pages.length}</dd></div>
        <div><dt>Not fully read</dt><dd>{gaps}</dd></div>
        <div><dt>Extracted items</dt><dd>{extraction.element_count.toLocaleString()}</dd></div>
        <div><dt>Extractor</dt><dd>{extraction.backend === 'docling' ? 'Docling + pdfplumber' : extraction.backend}</dd></div>
      </dl>
      {extraction.warnings.length > 0 && <ul className="warning-list">{extraction.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
    </>}
    {(error || data.error) && <p className="error" role="alert">{error || data.error}</p>}
  </section>
}

export function PagesView({ assessmentId, data, selectedId, onSelect, onOpenPage }: { assessmentId: string; data: EvidenceData; selectedId?: string; onSelect: (e: Evidence) => void; onOpenPage: (page: number) => void }) {
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<Evidence[]>([])
  const extraction = data.extraction
  useEffect(() => {
    if (!extraction) return
    let disposed = false
    void request<Evidence[]>(`/assessments/${assessmentId}/evidence?page=${page}&limit=200`).then(rows => { if (!disposed) setItems(rows) }).catch(() => {})
    return () => { disposed = true }
  }, [assessmentId, extraction?.id, page])
  if (!extraction) return <section className="view"><h2>Pages</h2><p className="muted">Pages appear after the report is extracted.</p></section>
  return <section className="view">
    <h2>Pages</h2>
    <p className="lead">Each cell is a page of the PDF, coloured by how well it was read. Select one to open it and list what was extracted from it.</p>
    <section className="panel"><h3>Page map</h3>
    <PageMap pages={extraction.pages} current={page} onOpen={n => { setPage(n); onOpenPage(n) }}/>
    <p className="links"><a className="text-link" target="_blank" rel="noreferrer" href={`/api/assessments/${assessmentId}/extraction/text?run_id=${encodeURIComponent(extraction.id)}`}>Read the extracted text ↗</a><a className="text-link" target="_blank" rel="noreferrer" href={`/api/assessments/${assessmentId}/artifacts/${extraction.artifact_id}`}>Raw extraction JSON ↗</a></p></section>
    <section className="panel"><h3>Extracted from page {page}</h3>
    <p className="hint">{items.length === 200 ? 'First 200 items.' : `${items.length} items.`}</p>
    <EvidenceList items={items} selectedId={selectedId} onSelect={onSelect} empty="Nothing was extracted from this page."/></section>
  </section>
}

export function SearchView({ assessmentId, data, selectedId, onSelect }: { assessmentId: string; data: EvidenceData; selectedId?: string; onSelect: (e: Evidence) => void }) {
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<Evidence[]>([])
  const [error, setError] = useState('')
  const extraction = data.extraction
  useEffect(() => {
    if (!extraction || !query.trim()) { setItems([]); return }
    let disposed = false
    const timer = window.setTimeout(() => { void request<Evidence[]>(`/assessments/${assessmentId}/evidence/search?q=${encodeURIComponent(query)}`).then(rows => { if (!disposed) { setItems(rows); setError('') } }).catch(e => { if (!disposed) setError(e.message) }) }, 200)
    return () => { disposed = true; window.clearTimeout(timer) }
  }, [assessmentId, extraction?.id, query])
  return <section className="view">
    <h2>Search the report</h2>
    <p className="lead">Find text or numbers. Selecting a result highlights it in the PDF, with its row and column labels in blue.</p>
    {!extraction ? <p className="muted">Search is available after the report is extracted.</p> : <section className="panel">
      <label>Search report<input autoFocus placeholder="Other income, Note 28, 2,000…" value={query} onChange={e => setQuery(e.target.value)}/></label>
      {error && <p className="error">{error}</p>}
      <p className="hint">{query.trim() ? `Top ${items.length} matches in the current extraction.` : 'Type a word, phrase or number.'}</p>
      {query.trim() && <EvidenceList items={items} selectedId={selectedId} onSelect={onSelect} empty="No matching evidence."/>}
    </section>}
  </section>
}

export function ReviewView({ data, onOpenEvidence }: { data: EvidenceData; onOpenEvidence: (id: string) => void }) {
  const coverage = data.coverage
  const model = useModelName()
  return <section className="view">
    <div className="panel-head"><h2>Model review</h2>{coverage?.run && <span className={`status ${coverage.run.status}`}>{coverage.run.status}</span>}</div>
    <p className="lead">{model} labels every extracted item so the investigation knows where income is discussed. This is not a financial decision.</p>
    {!coverage?.run ? <p className="muted">Not started. It runs after extraction.</p> : <>
      <section className="panel"><h3>Summary</h3>
      <dl className="facts">
        <div><dt>Reviewed</dt><dd>{coverage.reviewed_elements.toLocaleString()}</dd></div>
        {!!coverage.excluded_elements && <div><dt>Skipped</dt><dd>{coverage.excluded_elements.toLocaleString()}</dd></div>}
        <div><dt>Total items</dt><dd>{coverage.total_elements.toLocaleString()}</dd></div>
        <div><dt>Waiting</dt><dd>{coverage.pending_evidence_ids.length.toLocaleString()}</dd></div>
        <div><dt>Model and prompt</dt><dd>{coverage.run.model}, {coverage.run.prompt_version}</dd></div>
      </dl>
      {coverage.run.error && <p className="error">{coverage.run.error}</p>}
      <CoverageBar coverage={coverage}/>
      <BatchStrip batches={coverage.batches}/></section>
      <section className="panel"><h3>Results by item</h3>
      <Ledger items={coverage.items} onOpen={onOpenEvidence}/></section>
      <section className="panel"><h3>Document map</h3>
      <p className="hint">{coverage.sections.length} sections found from headings and contents pages.</p>
      <table className="map-table"><thead><tr><th>Section</th><th>Note</th><th>Scope</th></tr></thead><tbody>{coverage.sections.map(section => <tr key={section.evidence_id}><td><button className="text-button" onClick={() => onOpenEvidence(section.evidence_id)}>{section.title}</button></td><td>{section.note_number || '—'}</td><td>{section.scope}</td></tr>)}</tbody></table></section>
    </>}
  </section>
}
