import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { request } from './api'
import { TraceInspector } from './TraceInspector'
import { PdfSourceViewer } from './PdfSourceViewer'
import { CoverageBar } from './ReportOverview'
import { InvestigationView, sessionText } from './InvestigationView'
import { DossierLinks, LedgerBrief, LedgerView, outcomeText } from './LedgerView'
import { TimelineView } from './TimelineView'
import { ExtractionSummary, PagesView, ReviewView, SearchView, useEvidenceData } from './Views'
import type { Evidence } from './evidence-types'

type View = 'overview' | 'pages' | 'search' | 'review' | 'investigation' | 'ledger' | 'timeline' | 'trace'

type Assessment = {
  id: string; filename: string; sha256: string; status: string; stage: string; review_round: number;
  thread_id: string; error: string | null;
  mode: 'mock' | 'evidence'; latest_extraction_id: string | null;
  metadata: { issuer: string; fiscal_year_end: string; currency?: string | null; unit?: string | null };
  pending_review: { message: string; investigation?: { status: string; paused_reason: string | null; turns: number } } | null;
  result: { mode?: string; screening_result: string; message: string; ratio: string | null; ratio_percent?: string | null; settled_ratio_percent?: string | null
    calculation_version?: number; scope_note?: string } | null;
}
type Event = { id: number; stage: string; message: string; created_at: string }
const stages = [
  ['ingest_report', 'Ingest report'], ['prepare_evidence', 'Prepare evidence'],
  ['map_and_review_coverage', 'Map & review coverage'], ['investigate_income', 'Investigate income'],
  ['human_review', 'Human review'], ['calculate_and_report', 'Calculate & report'],
]

function label(value: string) { return value.replaceAll('_', ' ') }

export function App() {
  const [assessments, setAssessments] = useState<Assessment[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [assessment, setAssessment] = useState<Assessment | null>(null)
  const [events, setEvents] = useState<Event[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [health, setHealth] = useState<{ mode: string; model_calls_enabled: boolean } | null>(null)
  const [view, setView] = useState<View>('overview')
  const [creating, setCreating] = useState(false)
  const [showPdf, setShowPdf] = useState(true)
  const [selected, setSelected] = useState<Evidence | null>(null)
  const [context, setContext] = useState<Evidence[]>([])
  const [goTo, setGoTo] = useState<{ page: number; seq: number } | undefined>()
  const selection = useRef(0)
  const reviewAttempt = useRef<{ round: number; decision: string; note: string; requestId: string; ledgerRevision: number | null } | null>(null)
  const [ledgerRevision, setLedgerRevision] = useState<number | null>(null)
  const currentId = useRef<string | null>(null)
  currentId.current = selectedId

  useEffect(() => { void request<{mode:string;model_calls_enabled:boolean}>('/health').then(setHealth).catch(e => setError(e.message)) }, [])

  useEffect(() => {
    let disposed = false
    let inFlight = false
    async function refresh() {
      if (inFlight) return
      inFlight = true
      const id = currentId.current
      try {
        const list = await request<Assessment[]>('/assessments')
        if (disposed) return
        setAssessments(list)
        if (id) {
          const [record, history] = await Promise.all([
            request<Assessment>(`/assessments/${id}`), request<Event[]>(`/assessments/${id}/events`),
          ])
          if (!disposed && currentId.current === id) { setAssessment(record); setEvents(history) }
        }
      } catch (e) { if (!disposed) setError((e as Error).message) }
      finally { inFlight = false }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 1000)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [selectedId])

  function select(record: Assessment) {
    setAssessment(record); setSelectedId(record.id); setEvents([]); setNote(''); setError(''); reviewAttempt.current = null
    setCreating(false); setView('overview'); setSelected(null); setContext([]); setGoTo(undefined); setLedgerRevision(null)
  }

  /** Show an evidence item in the PDF, with its contextual records. */
  async function selectEvidence(element: Evidence) {
    const sequence = ++selection.current
    setSelected(element); setContext([])
    try {
      const response = await request<{ element: Evidence; context: Evidence[] }>(`/assessments/${currentId.current}/evidence/${encodeURIComponent(element.id)}`)
      if (sequence === selection.current) setContext(response.context)
    } catch (e) { if (sequence === selection.current) setError((e as Error).message) }
  }
  function openEvidence(id: string) {
    void request<{ element: Evidence }>(`/assessments/${currentId.current}/evidence/${encodeURIComponent(id)}`).then(r => selectEvidence(r.element)).catch(e => setError(e.message))
  }
  function openPage(page: number) { setSelected(null); setContext([]); setGoTo(g => ({ page, seq: (g?.seq ?? 0) + 1 })) }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    setBusy(true); setError('')
    try { select(await request<Assessment>('/assessments', { method: 'POST', body: new FormData(form) })); form.reset() }
    catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }

  async function start() {
    if (!assessment) return
    setBusy(true); setError('')
    try { setAssessment(await request<Assessment>(`/assessments/${assessment.id}/run`, { method: 'POST' })) }
    catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }

  async function review(decision: 'accept' | 'investigate') {
    if (!assessment) return
    const previous = reviewAttempt.current
    // Accepting an evidence review freezes the calculation from the ledger revision the reviewer saw (M5).
    const revision = assessment.mode === 'evidence' && decision === 'accept' ? ledgerRevision : null
    const attempt = previous && previous.round === assessment.review_round && previous.decision === decision && previous.note === note && previous.ledgerRevision === revision
      ? previous : { round: assessment.review_round, decision, note, requestId: crypto.randomUUID(), ledgerRevision: revision }
    reviewAttempt.current = attempt
    setBusy(true); setError('')
    try {
      const updated = await request<Assessment>(`/assessments/${assessment.id}/review`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: attempt.requestId, review_round: attempt.round, decision, note, ...(attempt.ledgerRevision != null ? { ledger_revision: attempt.ledgerRevision } : {}) }),
      })
      setAssessment(updated); setNote('')
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }

  const evidenceMode = assessment?.mode === 'evidence'
  const data = useEvidenceData(assessment?.id ?? null, assessment?.status ?? '', evidenceMode)
  const currentStage = stages.findIndex(([key]) => key === assessment?.stage)
  const mockMode = assessment?.mode === 'mock' || (!assessment && health?.mode === 'mock')
  const pdfVisible = !!assessment && evidenceMode && showPdf && !creating
  const gaps = data.extraction ? data.extraction.pages.filter(p => !['successful', 'blank'].includes(p.status)).length : null
  const views: [View, string, string | null][] = evidenceMode
    ? [['overview', 'Overview', assessment?.status === 'ready_for_review' ? 'Action' : null], ['pages', 'Pages', gaps ? `${gaps} gaps` : null], ['search', 'Search', null],
       ['review', 'Model review', data.coverage?.run ? data.coverage.run.status : null],
       ['investigation', 'Investigation', assessment?.pending_review?.investigation ? sessionText(assessment.pending_review.investigation.status) : null],
       ['ledger', 'Review & result', assessment?.status === 'ready_for_review' ? 'Decide' : assessment?.result?.calculation_version ? `v${assessment.result.calculation_version}` : null], ['timeline', 'Timeline & cost', null], ['trace', 'Trace', null]]
    : [['overview', 'Overview', assessment?.status === 'ready_for_review' ? 'Action' : null], ['timeline', 'Timeline & cost', null], ['trace', 'Trace', null]]
  const canRun = !!assessment && ['uploaded', 'interrupted', 'failed', 'needs_configuration'].includes(assessment.status)

  const uploadForm = <section className="view narrow"><h2>New assessment</h2><p className="lead">Upload an English annual report as a digital PDF.</p>
    <form onSubmit={upload}>
      <label>Company<input name="issuer" placeholder="Company name" required maxLength={200}/></label>
      <label>Financial year end<input name="fiscal_year_end" type="date" required/><span className="hint">The last day of the year the report covers, e.g. 31/12/2025. It is on the cover or in headings like “for the financial year ended…”.</span></label>
      <label>Financial report<input name="file" type="file" accept="application/pdf,.pdf" required/><span className="hint">PDF up to 50 MB. The original file is kept unchanged.</span></label>
      <button disabled={busy} type="submit">{busy ? 'Working…' : 'Create assessment'}</button>
    </form>
    <p className="hint about">{mockMode ? 'This backend runs the preserved M1 mock workflow.' : <>Extraction and search run on this computer. Haiku reviews the report when an API key is set{health && !health.model_calls_enabled ? '; no key is configured' : ''}. Haiku then investigates income and proposes findings. You decide on each one, and the business-income ratio is calculated from your decisions only.</>}</p>
  </section>

  const overview = assessment && <section className="view">
    <p className="file-line">Report file: <strong>{assessment.filename}</strong></p>
    {assessment.error && <p className="error" role="alert">{assessment.error}</p>}
    {assessment.status === 'ready_for_review' && <section className="panel review"><p className="hint">Your decision is needed (round {assessment.review_round})</p><h2>{assessment.mode === 'mock' ? 'Review the workflow demonstration' : 'Review the investigation'}</h2><p>{assessment.pending_review?.message}</p>
      {assessment.mode === 'evidence' && <LedgerBrief assessmentId={assessment.id} status={assessment.status} onOpen={() => setView('ledger')} onRevision={setLedgerRevision}/>}
      <p className="muted">{assessment.mode === 'mock' ? 'Accepting finishes this mock run.' : <>Check the proposals in <button className="text-button" onClick={() => setView('investigation')}>Investigation</button> and decide on each in <button className="text-button" onClick={() => setView('ledger')}>Review &amp; result</button>. Accepting freezes the calculation from your decisions; requesting another investigation sends your note to the investigator.</>} Acceptance concerns the business-income screen only, not overall Shariah compliance.</p><label>Review note<textarea value={note} onChange={e => setNote(e.target.value)} maxLength={4000} placeholder="Optional observations"/></label><div className="actions"><button className="secondary" disabled={busy} onClick={() => void review('investigate')}>Request another investigation</button><button disabled={busy} onClick={() => void review('accept')}>{assessment.mode === 'mock' ? 'Accept mock review' : 'Accept and freeze the result'}</button></div></section>}
    {assessment.result && (assessment.result.mode === 'mock' || !assessment.result.calculation_version
      ? <section className="panel result"><p className="hint">{assessment.mode === 'mock' ? 'Mock run complete' : 'Run complete'}</p><h2>Insufficient evidence</h2><p>{assessment.result.message}</p><p className="muted">No business-income ratio has been calculated.</p></section>
      : <section className={`panel result ${assessment.result.screening_result}`}><p className="hint">Reviewed result, version {assessment.result.calculation_version}</p><h2>{outcomeText(assessment.result.screening_result)}{assessment.result.ratio_percent ? `: ${Number(assessment.result.ratio_percent).toLocaleString('en-MY', { maximumFractionDigits: 4 })}%` : ''}</h2><p>{assessment.result.message}</p><p className="muted">{assessment.result.scope_note} <button className="text-button" onClick={() => setView('ledger')}>Open Review &amp; result</button></p><DossierLinks assessmentId={assessment.id} version={assessment.result.calculation_version}/></section>)}
    <section className="panel"><h3>Workflow</h3>
      <ol className="stepper" aria-label="Workflow stages">{stages.map(([key, title], index) => <li key={key} className={index === currentStage ? 'current' : index < currentStage ? 'past' : ''} aria-current={index === currentStage ? 'step' : undefined}><span aria-hidden="true">{index < currentStage ? '✓' : index + 1}</span>{title}</li>)}</ol>
    </section>
    {evidenceMode && <ExtractionSummary assessmentId={assessment.id} data={data} status={assessment.status} onReextracted={() => { setSelected(null); setContext([]); setAssessment(a => a ? { ...a, status: 'running' } : a) }}/>}
    {evidenceMode && data.coverage?.run && <section className="panel"><div className="panel-head"><h3>Model review</h3><button className="text-button" onClick={() => setView('review')}>Open model review</button></div><CoverageBar coverage={data.coverage}/></section>}
    <section className="panel"><h3>Timeline</h3>{events.length === 0 ? <p className="muted">Run the workflow to see its steps.</p> : <ol className="timeline">{events.map(event => <li key={event.id}><span className="dot"/><div><strong>{label(event.stage)}</strong><p>{event.message}</p><time>{new Date(event.created_at).toLocaleString()}</time></div></li>)}</ol>}</section>
    <details className="tech"><summary>Technical details</summary><dl className="metadata"><div><dt>Document version</dt><dd>{assessment.id} / v1</dd></div><div><dt>SHA-256</dt><dd>{assessment.sha256}</dd></div><div><dt>Persistent thread</dt><dd>{assessment.thread_id}</dd></div></dl></details>
  </section>

  return <div className={`app ${pdfVisible ? 'with-pdf' : ''}`}>
    <header className="topbar">
      <div className="brand"><span className="mark">B</span><strong>Bursa screening</strong></div>
      {assessment && !creating ? <div className="topbar-title"><h1>{assessment.metadata.issuer}</h1><span className="hint">Year ended {assessment.metadata.fiscal_year_end}</span><span className={`status ${assessment.status}`}>{label(assessment.status)}</span></div> : <div className="topbar-title"/>}
      <div className="topbar-actions">
        {mockMode && <span className="status">Mock workflow</span>}
        {health && !health.model_calls_enabled && !mockMode && <span className="status needs_configuration" title="Set ANTHROPIC_API_KEY in the .env file in the project root, then restart the backend.">No API key</span>}
        {assessment && !creating && <a className="text-link" href={`/api/assessments/${assessment.id}/document`} target="_blank" rel="noreferrer">Original PDF ↗</a>}
        {assessment && !creating && evidenceMode && <button className="secondary small-button" aria-pressed={showPdf} onClick={() => setShowPdf(v => !v)}>{showPdf ? 'Hide PDF' : 'Show PDF'}</button>}
        {canRun && !creating && <button className="small-button" disabled={busy} onClick={() => void start()}>{assessment!.status === 'uploaded' ? assessment!.mode === 'mock' ? 'Run mock workflow' : 'Extract and review report' : 'Resume workflow'}</button>}
      </div>
    </header>
    <nav className="rail" aria-label="Assessments and views">
      <button className={`new-button ${creating || !assessment ? 'active' : ''}`} onClick={() => setCreating(true)}>+ New assessment</button>
      <h2 className="rail-head">Assessments</h2>
      {assessments.length === 0 ? <p className="hint">Uploaded reports appear here.</p> : <ul className="saved">{assessments.map(item => <li key={item.id}><button className={`assessment-link ${selectedId === item.id && !creating ? 'selected' : ''}`} onClick={() => select(item)}>{item.metadata.issuer}<span className="sub"><span>{item.metadata.fiscal_year_end}</span><span className={`state ${item.status}`}>{label(item.status)}</span></span></button></li>)}</ul>}
      {assessment && !creating && <><h2 className="rail-head">Views</h2><ul className="views">{views.map(([key, title, badge]) => <li key={key}><button className={`view-link ${view === key ? 'active' : ''}`} aria-current={view === key ? 'page' : undefined} onClick={() => setView(key)}>{title}{badge && <span className={`badge ${badge === 'Action' ? 'action' : ''}`}>{badge}</span>}</button></li>)}</ul></>}
    </nav>
    <main className="pane">
      {error && <div className="error" role="alert">{error}</div>}
      {creating || !assessment ? uploadForm : <>
        {view === 'overview' && overview}
        {view === 'pages' && <PagesView assessmentId={assessment.id} data={data} selectedId={selected?.id} onSelect={e => void selectEvidence(e)} onOpenPage={openPage}/>}
        {view === 'search' && <SearchView assessmentId={assessment.id} data={data} selectedId={selected?.id} onSelect={e => void selectEvidence(e)}/>}
        {view === 'review' && <ReviewView data={data} onOpenEvidence={openEvidence}/>}
        {view === 'ledger' && <LedgerView key={`ledger-${assessment.id}`} assessmentId={assessment.id} status={assessment.status} onOpenEvidence={openEvidence}/>}
        {view === 'investigation' && <InvestigationView key={`inv-${assessment.id}`} assessmentId={assessment.id} status={assessment.status} onOpenEvidence={openEvidence}/>}
        {view === 'timeline' && <TimelineView key={`timeline-${assessment.id}`} assessmentId={assessment.id} status={assessment.status} onOpenTrace={() => setView('trace')}/>}
        {view === 'trace' && <TraceInspector key={`traces-${assessment.id}`} assessmentId={assessment.id} status={assessment.status} onOpenPage={evidenceMode ? openPage : undefined}/>}
      </>}
    </main>
    {pdfVisible && assessment && <aside className="pdf-pane" aria-label="Original PDF">
      {selected && <div className="selected-evidence"><strong>{selected.text.slice(0, 400)}</strong>{selected.rationale && <p>Reviewer rationale: {selected.rationale}</p>}<details><summary>Evidence details</summary><dl className="metadata"><div><dt>Kind</dt><dd>{selected.kind}, from {selected.source}</dd></div><div><dt>Evidence ID</dt><dd>{selected.id}</dd></div><div><dt>Original SHA-256</dt><dd>{selected.document_sha256}</dd></div></dl></details></div>}
      <PdfSourceViewer assessmentId={assessment.id} evidence={selected} context={context} canAnnotate={assessment.status !== 'running'} goTo={goTo} onSaved={element => void selectEvidence(element)}/>
    </aside>}
  </div>
}
