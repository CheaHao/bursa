import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { request } from './api'
import { EvidenceWorkspace } from './EvidenceWorkspace'
import { TraceInspector } from './TraceInspector'

type Assessment = {
  id: string; filename: string; sha256: string; status: string; stage: string; review_round: number;
  thread_id: string; error: string | null;
  mode: 'mock' | 'evidence'; latest_extraction_id: string | null;
  metadata: { issuer: string; fiscal_year_end: string; currency?: string | null; unit?: string | null };
  pending_review: { message: string } | null;
  result: { screening_result: string; message: string; ratio: null } | null;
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
  const reviewAttempt = useRef<{ round: number; decision: string; note: string; requestId: string } | null>(null)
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
  }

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
    const attempt = previous && previous.round === assessment.review_round && previous.decision === decision && previous.note === note
      ? previous : { round: assessment.review_round, decision, note, requestId: crypto.randomUUID() }
    reviewAttempt.current = attempt
    setBusy(true); setError('')
    try {
      const updated = await request<Assessment>(`/assessments/${assessment.id}/review`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: attempt.requestId, review_round: attempt.round, decision, note }),
      })
      setAssessment(updated); setNote('')
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }

  const currentStage = stages.findIndex(([key]) => key === assessment?.stage)
  return <div className="shell">
    <header><div className="brand"><span className="mark">B</span><div><strong>Bursa screening</strong><span>Business-income research workspace</span></div></div><span className="pill">Evidence · coverage · traceability</span></header>
    <div className="notice">{assessment?.mode === 'mock' || (!assessment && health?.mode === 'mock') ? <><strong>Mock workflow</strong> — this assessment uses the preserved M1 demonstration.</> : <><strong>Evidence workspace</strong> — extraction and search run locally. Haiku performs first-pass coverage when configured; income investigation and ratio calculation remain later milestones.{health && !health.model_calls_enabled ? ' Anthropic API key is not configured.' : ''}</>}</div>
    <main>
      <aside>
        <section className="card"><div className="eyebrow">01 / New assessment</div><h1>Upload a report</h1><p className="muted">Start with an English digital annual report.</p>
          <form onSubmit={upload}>
            <label>Company<input name="issuer" placeholder="Company name" required maxLength={200}/></label>
            <label>Financial year end<input name="fiscal_year_end" type="date" required/><span className="hint">The last day of the year the report covers, e.g. 31/12/2025. It is on the cover or in headings like “for the financial year ended…”.</span></label>
            <label>Financial report<input name="file" type="file" accept="application/pdf,.pdf" required/></label>
            <span className="hint">PDF · up to 50 MB · original file retained</span>
            <button disabled={busy} type="submit">{busy ? 'Working…' : 'Create assessment'}</button>
          </form>
        </section>
        <section className="card"><div className="eyebrow">Saved locally</div><h2>Assessments</h2>{assessments.length === 0 ? <p className="muted">Uploaded reports will appear here.</p> : <ul className="saved">{assessments.map(item => <li key={item.id}><button className={`assessment-link ${selectedId === item.id ? 'selected' : ''}`} onClick={() => select(item)}><strong>{item.metadata.issuer}</strong><span>{item.metadata.fiscal_year_end} · {label(item.status)}</span></button></li>)}</ul>}</section>
      </aside>
      <div className="workspace">
        {error && <div className="error" role="alert">{error}</div>}
        {!assessment ? <section className="card empty"><div className="eyebrow">Evidence starts here</div><h2>A clear path from report to review.</h2><p>Upload a PDF or select a saved assessment to explore the six-stage workflow.</p><div className="preview">Ingest → Prepare → Map → Investigate → Review → Report</div></section> : <>
          <section className="card"><div className="row"><div><div className="eyebrow">Assessment workspace</div><h1>{assessment.metadata.issuer}</h1><p className="muted">Year ended {assessment.metadata.fiscal_year_end} · {assessment.filename}</p></div><span className={`status ${assessment.status}`}>{label(assessment.status)}</span></div>
            <ol className="stages">{stages.map(([key, title], index) => <li key={key} className={index === currentStage ? 'current' : index < currentStage ? 'past' : ''}><span>{index + 1}</span>{title}</li>)}</ol>
            <dl className="metadata"><div><dt>Document version</dt><dd>{assessment.id} / v1</dd></div><div><dt>SHA-256</dt><dd>{assessment.sha256}</dd></div><div><dt>Persistent thread</dt><dd>{assessment.thread_id}</dd></div></dl>
            <div className="actions"><a className="text-link" href={`/api/assessments/${assessment.id}/document`} target="_blank" rel="noreferrer">Open original PDF ↗</a>{['uploaded', 'interrupted', 'failed', 'needs_configuration'].includes(assessment.status) && <button disabled={busy} onClick={() => void start()}>{assessment.status === 'uploaded' ? assessment.mode === 'mock' ? 'Run mock workflow' : 'Extract and review report' : 'Resume workflow'}</button>}</div>
            {assessment.error && <p className="error" role="alert">{assessment.error}</p>}
          </section>
          {assessment.mode === 'evidence' && <EvidenceWorkspace key={assessment.id} assessmentId={assessment.id} status={assessment.status} onUpdated={() => setAssessment(current => current ? {...current,status:'running'} : current)}/>}
          {assessment.status === 'ready_for_review' && <section className="card review"><div className="eyebrow">Human checkpoint · round {assessment.review_round}</div><h2>{assessment.mode === 'mock' ? 'Review the workflow demonstration' : 'Review evidence preparation'}</h2><p>{assessment.pending_review?.message}</p><p className="muted">{assessment.mode === 'mock' ? 'Accepting finishes this mock run.' : 'The income investigator remains a placeholder until M4.'} Acceptance does not approve a company or a financial screening result.</p><label>Review note<textarea value={note} onChange={e => setNote(e.target.value)} maxLength={4000} placeholder="Optional observations"/></label><div className="actions"><button className="secondary" disabled={busy} onClick={() => void review('investigate')}>Request another investigation</button><button disabled={busy} onClick={() => void review('accept')}>{assessment.mode === 'mock' ? 'Accept mock review' : 'Accept evidence review'}</button></div></section>}
          {assessment.result && <section className="card result"><div className="eyebrow">Mock run complete</div><h2>Insufficient evidence</h2><p>{assessment.result.message}</p><p className="muted">No business-income ratio has been calculated.</p></section>}
          <section className="card"><div className="eyebrow">Execution history</div><h2>Workflow timeline</h2>{events.length === 0 ? <p className="muted">Run the workflow to see its steps.</p> : <ol className="timeline">{events.map(event => <li key={event.id}><span className="dot"/><div><strong>{label(event.stage)}</strong><p>{event.message}</p><time>{new Date(event.created_at).toLocaleString()}</time></div></li>)}</ol>}</section>
          <TraceInspector key={`traces-${assessment.id}`} assessmentId={assessment.id} status={assessment.status}/>
        </>}
      </div>
    </main><footer>Local proof of concept · Business-income screening only</footer>
  </div>
}
