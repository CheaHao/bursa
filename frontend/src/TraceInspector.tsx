import { useEffect, useState } from 'react'
import { request } from './api'

type Trace = { id: string; name: string; category: string; parent_id: string | null; status: string; started_at: string; duration_ms: number | null; trace_id: string; span_id: string; error: string | null; metadata: Record<string, unknown> }
type Detail = Trace & { input: unknown; output: unknown; steps: { id: number; name: string; created_at: string; data: unknown }[] }
type Row = { trace: Trace; depth: number; childCount: number }

function artifactReferences(value: unknown): string[] {
  if (!value || typeof value !== 'object') return []
  return Object.entries(value).flatMap(([key, item]) => key.endsWith('artifact_id') && typeof item === 'string' ? [item] : artifactReferences(item))
}

const label = (name: string) => { const text = name.replaceAll('_', ' '); return text.charAt(0).toUpperCase() + text.slice(1) }

/** Order traces as a tree (parents before children) and record each one's nesting depth. */
function buildTree(traces: Trace[]): Row[] {
  const ids = new Set(traces.map(t => t.id))
  const children = new Map<string | null, Trace[]>()
  for (const t of traces) {
    const parent = t.parent_id && ids.has(t.parent_id) ? t.parent_id : null
    children.set(parent, [...(children.get(parent) ?? []), t])
  }
  for (const list of children.values()) list.sort((a, b) => a.started_at.localeCompare(b.started_at))
  const rows: Row[] = []
  const visit = (parent: string | null, depth: number) => {
    for (const t of children.get(parent) ?? []) {
      rows.push({ trace: t, depth, childCount: children.get(t.id)?.length ?? 0 })
      visit(t.id, depth + 1)
    }
  }
  visit(null, 0)
  return rows
}

function formatDuration(ms: number) {
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`
  return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`
}

const RUNNING = new Set(['running', 'pending', 'in_progress', 'started'])
const FAILED = new Set(['failed', 'error', 'blocked', 'cancelled'])

function statusText(trace: Trace) {
  if (trace.duration_ms !== null) return `${label(trace.status)} · ${formatDuration(trace.duration_ms)}`
  if (RUNNING.has(trace.status)) return `Running… ${formatDuration(Date.now() - new Date(trace.started_at).getTime())} so far`
  return label(trace.status)
}
const statusTone = (status: string) => RUNNING.has(status) ? 'running' : FAILED.has(status) ? 'failed' : 'done'

/** Step names shown in the Process list. Extraction reads the PDF twice: a fast
 *  text-layer pass (pdfplumber), then a slower layout pass (Docling) from page 1 again. */
const STEP_LABELS: Record<string, string> = {
  native_page_processed: 'Pass 1 · text layer read',
  native_text_and_geometry: 'Pass 1 finished',
  docling_progress: 'Pass 2 · layout analysis',
  docling_conversion: 'Pass 2 finished',
  docling_fallback: 'Pass 2 failed, using pass 1 only',
  persist_versioned_evidence: 'Results saved',
  reuse_existing_extraction: 'Reused an earlier extraction',
}
const stepLabel = (name: string) => STEP_LABELS[name] ?? label(name)

const PHASES: Record<string, string> = {
  initialize: 'Loading the layout models (slow only the first time)',
  build: 'Analysing each page: layout, text blocks, tables',
  assemble: 'Putting pages together into one document',
  enrich: 'Extra enrichment (pictures, formulas)',
}

/** Docling progress events, in words. */
function doclingSummary(d: Record<string, unknown>): string | null {
  switch (d.kind) {
    case 'document_started': return 'Started reading the PDF again from page 1'
    case 'phase_started': return PHASES[String(d.phase)] ?? `Phase: ${String(d.phase)}`
    case 'page_completed': return `Page ${d.page_no} done${d.success === false ? ' (failed)' : ''} · ${d.completed_pages} of ${d.total_pages} pages`
    case 'enrichment_progress': return `${d.label}: ${d.completed_items} of ${d.total_items}`
    case 'document_completed': return `Finished · ${String(d.status).split('.').pop()?.toLowerCase().replace('_', ' ')}`
    default: return null
  }
}

/** One readable line for a process step, built from the most telling fields. */
function stepSummary(data: unknown): string {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return Array.isArray(data) ? `${data.length} items` : String(data ?? '')
  const d = data as Record<string, unknown>
  const docling = doclingSummary(d)
  if (docling) return docling
  const parts: string[] = []
  if (d.page !== undefined) parts.push(`Page ${d.page}`)
  for (const key of ['status', 'count', 'message']) {
    const v = d[key]
    if (v !== undefined && v !== null && typeof v !== 'object') parts.push(String(v))
  }
  const counts = (d.content as { counts?: Record<string, number> } | undefined)?.counts
  if (counts) parts.push(`${(counts.heading ?? 0) + (counts.paragraph ?? 0)} text lines, ${counts.table ?? 0} tables, ${counts.value ?? 0} numbers`)
  if (typeof d.reason === 'string') parts.push(d.reason)
  return parts.length ? parts.join(' · ') : `${Object.keys(d).length} fields`
}

/** The PDF page an event is about, if any. */
const eventPage = (data: unknown) => { const d = data as Record<string, unknown> | null; const p = d && (d.page ?? (d.kind === 'page_completed' ? d.page_no : undefined)); return typeof p === 'number' ? p : null }

export function TraceInspector({ assessmentId, status, onOpenPage }: { assessmentId: string; status: string; onOpenPage?: (page: number) => void }) {
  const [traces,setTraces] = useState<Trace[]>([])
  const [selected,setSelected] = useState<string | null>(null)
  const [detail,setDetail] = useState<Detail | null>(null)
  const [error,setError] = useState('')
  useEffect(() => {
    let disposed = false, inFlight = false
    async function load() {
      if (inFlight) return
      inFlight = true
      try {
        const rows = await request<Trace[]>(`/assessments/${assessmentId}/traces`)
        if (!disposed) setTraces(rows)
        if (selected) {
          const record = await request<Detail>(`/assessments/${assessmentId}/traces/${selected}`)
          if (!disposed) setDetail(record)
        }
      } catch(e) { if (!disposed) setError((e as Error).message) }
      finally { inFlight = false }
    }
    void load()
    const timer = window.setInterval(() => void load(), 1500)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [assessmentId, selected, status])

  const rows = buildTree(traces)
  const parentName = detail?.parent_id ? traces.find(t => t.id === detail.parent_id)?.name : undefined

  return <section className="view"><h2>Processing trace</h2>
    <p className="muted">Each upload runs as a pipeline of steps. Indented steps are part of the step above them, so a step stays “running” until everything inside it finishes. Select a step to see what went in, what happened, and what came out.</p>
    {error && <p className="error">{error}</p>}
    <div className="trace-layout">
      <div className="trace-list" role="tree">
        {rows.length === 0 && <p className="muted">Run an assessment to record traces.</p>}
        {rows.map(({ trace, depth, childCount }) => <button role="treeitem" aria-level={depth + 1} style={{ marginLeft: depth * 14 }} className={`trace-entry ${depth ? 'nested' : ''} ${selected === trace.id ? 'selected' : ''}`} key={trace.id} onClick={() => { setSelected(trace.id); setDetail(null) }}>
          <span className="trace-category">{trace.category}{childCount ? ` · ${childCount} sub-step${childCount > 1 ? 's' : ''}` : ''}</span>
          <strong>{label(trace.name)}</strong>
          <span className={`trace-status ${statusTone(trace.status)}`}>{statusText(trace)}</span>
        </button>)}
      </div>
      <div className="trace-detail">{!detail ? <p className="muted">Choose a step on the left.</p> : <>
        <h3>{label(detail.name)}</h3>
        <dl className="facts compact"><div><dt>Status</dt><dd><span className={`trace-status ${statusTone(detail.status)}`}>{statusText(detail)}</span></dd></div><div><dt>Started</dt><dd>{new Date(detail.started_at).toLocaleString()}</dd></div><div><dt>Part of</dt><dd>{parentName ? label(parentName) : 'Top level'}</dd></div></dl>
        {detail.error && <p className="error">{detail.error}</p>}
        <details open><summary>Input — what this step received</summary><pre>{JSON.stringify(detail.input,null,2)}</pre></details>
        <details open><summary>Process — {detail.steps.length} event{detail.steps.length === 1 ? '' : 's'} recorded (click one for full data)</summary>
          {detail.steps.length ? detail.steps.map(step => <details className="process-step" key={step.id}>
            <summary><strong>{stepLabel(step.name)}</strong><span className="step-summary">{stepSummary(step.data)}</span><time>{new Date(step.created_at).toLocaleTimeString()}</time></summary>
            {onOpenPage && eventPage(step.data) !== null && <button className="secondary small-button" onClick={() => onOpenPage(eventPage(step.data)!)}>Show page {eventPage(step.data)} in the PDF</button>}
            <pre>{JSON.stringify(step.data,null,2)}</pre>
          </details>) : <p className="muted">No intermediate steps recorded.</p>}
        </details>
        <details open><summary>Output — what this step produced</summary>{detail.output == null && RUNNING.has(detail.status) ? <p className="muted">Not finished yet.</p> : <pre>{JSON.stringify(detail.output,null,2)}</pre>}</details>
        <details><summary>Technical IDs & metadata</summary><dl className="metadata"><div><dt>Trace ID</dt><dd>{detail.trace_id}</dd></div><div><dt>Span ID</dt><dd>{detail.span_id}</dd></div><div><dt>Parent record</dt><dd>{detail.parent_id || 'Root'}</dd></div></dl><pre>{JSON.stringify(detail.metadata,null,2)}</pre></details>
        {detail.name === 'extract_document' && typeof (detail.output as { run_id?: unknown } | null)?.run_id === 'string' && <p><a className="text-link" target="_blank" rel="noreferrer" href={`/api/assessments/${assessmentId}/extraction/text?run_id=${encodeURIComponent((detail.output as { run_id: string }).run_id)}`}>Read the extracted text ↗</a></p>}
        {[...new Set(artifactReferences({input:detail.input,output:detail.output,steps:detail.steps}))].map(id => <p key={id}><a className="text-link" target="_blank" rel="noreferrer" href={`/api/assessments/${assessmentId}/artifacts/${id}`}>Inspect artifact {id} ↗</a></p>)}
      </>}</div>
    </div></section>
}
