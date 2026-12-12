import { useEffect, useRef, useState } from 'react'
import { request } from './api'
import type { Coverage, Evidence, Extraction } from './evidence-types'
import { PdfSourceViewer } from './PdfSourceViewer'

type Progress = { phase: string; step: number; steps: number; done: number; total: number | null }
type ExtractionState = { has_extraction: boolean; outdated: boolean; progress: Progress | null }

function ProgressBanner({ progress }: { progress: Progress }) {
  const percent = progress.total ? Math.round(100 * progress.done / progress.total) : null
  return <div className="extract-notice running" role="status">
    <strong>Extracting the report… step {progress.step} of {progress.steps}: {progress.phase}</strong>
    <span>{progress.total ? `Page ${progress.done} of ${progress.total}` : `${progress.done} pages read`}{progress.step === 2 ? ' · pages finish in batches, so the count can pause for a few minutes' : ''}</span>
    {percent !== null && <div className="progress"><div style={{ width: `${percent}%` }}/></div>}
  </div>
}

export function EvidenceWorkspace({ assessmentId, status, onUpdated }: { assessmentId: string; status: string; onUpdated: () => void }) {
  const [extraction,setExtraction] = useState<Extraction | null>(null)
  const [coverage,setCoverage] = useState<Coverage | null>(null)
  const [elements,setElements] = useState<Evidence[]>([])
  const [selected,setSelected] = useState<Evidence | null>(null)
  const [context,setContext] = useState<Evidence[]>([])
  const [query,setQuery] = useState('')
  const [page,setPage] = useState(1)
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const [state,setState] = useState<ExtractionState | null>(null)
  const selectionSequence=useRef(0)
  useEffect(() => {
    let disposed = false
    async function load() {
      try {
        const [run,review,current] = await Promise.all([request<Extraction | null>(`/assessments/${assessmentId}/extraction`), request<Coverage>(`/assessments/${assessmentId}/coverage`), request<ExtractionState>(`/assessments/${assessmentId}/extraction/status`)])
        if (!disposed) { setExtraction(run); setCoverage(review); setState(current) }
      } catch(e) { if (!disposed) setError((e as Error).message) }
    }
    void load()
    const timer = window.setInterval(() => void load(), 1800)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [assessmentId,status])
  useEffect(() => {
    let disposed = false
    if (!extraction) return
    const path = query.trim() ? `/assessments/${assessmentId}/evidence/search?q=${encodeURIComponent(query)}` : `/assessments/${assessmentId}/evidence?page=${page}&limit=100`
    const timer = window.setTimeout(() => { void request<Evidence[]>(path).then(rows => { if (!disposed) setElements(rows) }).catch(e => { if (!disposed) setError(e.message) }) }, 200)
    return () => { disposed = true; window.clearTimeout(timer) }
  }, [assessmentId,extraction?.id,page,query])

  async function select(element: Evidence) {
    const sequence=++selectionSequence.current
    setSelected(element); setContext([])
    try {
      const response = await request<{element: Evidence; context: Evidence[]}>(`/assessments/${assessmentId}/evidence/${encodeURIComponent(element.id)}`)
      if(sequence===selectionSequence.current) setContext(response.context)
    } catch(e) { if(sequence===selectionSequence.current) setError((e as Error).message) }
  }
  async function reextract() {
    setBusy(true); setError('')
    try { await request(`/assessments/${assessmentId}/extractions`, {method:'POST'}); setSelected(null); setContext([]); onUpdated() }
    catch(e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  if (!extraction) return <section className="card"><div className="eyebrow">Source evidence</div><h2>Extraction pending</h2>{state?.progress && <ProgressBanner progress={state.progress}/>}<p className="muted">Run the workflow to extract source text, tables and coordinates. Evidence is preserved even if model coverage later waits for configuration.</p>{error && <p className="error">{error}</p>}</section>
  return <>
    <section className="card"><div className="row"><div><div className="eyebrow">Traceability · original document → extraction → evidence</div><h2>Source evidence workspace</h2></div><button className="secondary" disabled={status === 'running' || busy} onClick={() => void reextract()} title="Read the PDF again from scratch. The current extraction is kept as an older version.">Re-extract document</button></div>
      {state?.progress && <ProgressBanner progress={state.progress}/>}
      {!state?.progress && state?.outdated && status !== 'running' && <div className="extract-notice outdated"><strong>This extraction was made with older settings.</strong><span>The extractor has been improved since. Re-extract to apply the changes; it takes a few minutes per 100 pages.</span><button disabled={busy} onClick={() => void reextract()}>Re-extract now</button></div>}
      <p className="hint">Run {extraction.id} · {extraction.backend} · {extraction.status} · {extraction.pages.length} pages · {extraction.element_count} elements</p><a className="text-link" target="_blank" rel="noreferrer" href={`/api/assessments/${assessmentId}/artifacts/${extraction.artifact_id}`}>Inspect hashed raw extraction JSON ↗</a> · <a className="text-link" target="_blank" rel="noreferrer" href={`/api/assessments/${assessmentId}/extraction/text?run_id=${encodeURIComponent(extraction.id)}`}>Readable text ↗</a>
      {extraction.warnings.map((warning,i) => <p className="error" key={i}>{warning}</p>)}{error && <p className="error" role="alert">{error}</p>}
      <details className="page-manifest"><summary>Page extraction coverage ({extraction.pages.filter(p => !['successful','blank'].includes(p.status)).length} gaps)</summary><div className="page-list">{extraction.pages.map(p => <button key={p.page} className={`page-status ${p.status}`} onClick={() => { setPage(p.page); setQuery('') }}><strong>Page {p.page}</strong><span>{p.status} · {p.rotation}°</span>{p.reason && <small>{p.reason}</small>}</button>)}</div></details>
      <div className="evidence-layout"><div className="evidence-list"><label>Search report<input placeholder="Other income, Note 28, 2,000…" value={query} onChange={e => setQuery(e.target.value)}/></label><div className="evidence-pagination"><label>List page<input type="number" min={1} max={extraction.pages.length} value={page} onChange={e => setPage(Math.max(1,Math.min(extraction.pages.length,Number(e.target.value)||1)))}/></label><span className="hint">{query ? 'Top 20 matches' : 'Up to 100 elements'}</span></div>
        <div className="evidence-results">{elements.map(element => <button key={element.id} className={`evidence-entry ${element.id === selected?.id ? 'selected' : ''}`} onClick={() => void select(element)}><span>{element.kind} · p.{element.page} · {element.source}</span><strong>{element.text.slice(0,200)}</strong><small>{element.bbox ? `${element.granularity} location` : 'Location unavailable'}</small></button>)}{!elements.length && <p className="muted">No matching evidence.</p>}</div>
      </div><div className="evidence-source">{selected && <div className="selected-evidence"><strong>{selected.text.slice(0,500)}</strong><p className="hint">Evidence ID: {selected.id}</p><p className="hint">Original SHA-256: {selected.document_sha256}</p>{selected.rationale && <p>Reviewer rationale: {selected.rationale}</p>}</div>}<PdfSourceViewer assessmentId={assessmentId} evidence={selected} context={context} canAnnotate={status !== 'running'} onSaved={element => { setElements(rows => [element,...rows]); void select(element) }}/></div></div>
    </section>
    <section className="card"><div className="eyebrow">Whole-report first pass · Haiku 5.5</div><h2>Coverage and navigation map</h2><p>{coverage?.reviewed_elements || 0} reviewed{coverage?.excluded_elements ? ` + ${coverage.excluded_elements} skipped as duplicates or repeated headers` : ''} of {coverage?.total_elements || 0} elements · {coverage?.run?.status || 'Not started'}</p>{coverage && <p className="hint">{(['relevant','context','uncertain','apparently_unrelated','excluded_duplicate','excluded_furniture','unreviewed'] as const).map(c => [c, coverage.items.filter(i => i.classification === c).length] as const).filter(([,n]) => n).map(([c,n]) => `${c.replace('_',' ')}: ${n}`).join(' · ')}</p>}<p className="muted">{coverage?.note}</p>{coverage?.run?.error && <p className="error">{coverage.run.error}</p>}
      <div className="coverage-batches">{coverage?.batches.map(batch => <span className={`status ${batch.status}`} key={batch.id}>Batch {batch.ordinal+1}: {batch.status}</span>)}</div>
      <details><summary>Evidence review ledger ({coverage?.items.length || 0})</summary><div className="coverage-ledger">{coverage?.items.map(item => <div key={item.evidence_id}><button className="text-button" onClick={() => { void request<{element:Evidence}>(`/assessments/${assessmentId}/evidence/${encodeURIComponent(item.evidence_id)}`).then(r => select(r.element)).catch(e => setError(e.message)) }}>{item.evidence_id}</button><strong>{item.classification}</strong><p>{item.reason}</p></div>)}</div></details>
      <details><summary>Document map ({coverage?.sections.length || 0})</summary>{coverage?.sections.map(section => <div className="section-entry" key={section.evidence_id}><button className="text-button" onClick={() => { void request<{element:Evidence}>(`/assessments/${assessmentId}/evidence/${encodeURIComponent(section.evidence_id)}`).then(r => select(r.element)).catch(e => setError(e.message)) }}>{section.title}</button><span>Note {section.note_number || '—'} · scope: {section.scope}</span><code>{section.evidence_id}</code></div>)}</details>
    </section>
  </>
}
