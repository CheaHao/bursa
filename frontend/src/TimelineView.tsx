import { useEffect, useState } from 'react'
import { request } from './api'

type Usage = { calls: number; failed: number; input_tokens: number; output_tokens: number; cache_read_input_tokens: number; cache_creation_input_tokens: number; estimated_usd: number }
type Node = { trace_id: string; name: string; status: string; started_at: string; ended_at: string | null; duration_ms: number | null; error: string | null }
type Failure = { trace_id: string; name: string; category: string; status: string; error: string | null; started_at: string; execution_id: string }
type Execution = { trace_id: string; status: string; started_at: string; ended_at: string | null; duration_ms: number | null; nodes: Node[]; stages: string[]
  usage: Usage; tool_calls: number; tool_calls_refused: number; refused_by_tool: Record<string, number>
  versions: { step: string; label: string; model: string | null; prompt_version: string | null; calls: number }[]; errors: Failure[]; error_count: number }
type Timeline = {
  totals: Usage & { model_calls: number; model_calls_failed: number; tool_calls: number; tool_calls_refused: number; executions: number; errors: number; workflow_ms: number }
  by_model_step: (Usage & { name: string; label: string; models: Record<string, number>; prompt_versions: Record<string, number> })[]
  refused_by_tool: Record<string, number>; executions: Execution[]; errors: Failure[]
  other_records: { trace_id: string; name: string; category: string; status: string; started_at: string; duration_ms: number | null }[]
  validation: { round?: number; refused_calls: { turn: number; tool: string; status: string; reason: string }[]; second_check: Record<string, number> }
  pricing_basis: string
}

const STAGE: Record<string, string> = {
  ingest_report: 'Ingest', prepare_evidence: 'Extract', map_and_review_coverage: 'Coverage', investigate_income: 'Investigate',
  human_review: 'Review', calculate_and_report: 'Calculate',
}
const words = (name: string) => { const t = name.replaceAll('_', ' ').replaceAll('.', ' · '); return t.charAt(0).toUpperCase() + t.slice(1) }
const num = (n: number) => n.toLocaleString('en-MY')
const usd = (n: number) => `US$${n.toFixed(n < 1 ? 4 : 2)}`

function duration(ms: number | null) {
  if (ms === null) return 'still running'
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`
  return `${Math.floor(ms / 3_600_000)} h ${Math.round((ms % 3_600_000) / 60_000)} min`
}

const RUN_STATUS: Record<string, string> = { completed: 'Completed', paused: 'Paused for review', failed: 'Failed', blocked: 'Blocked', interrupted: 'Interrupted', running: 'Running' }

/** One workflow run: which stages ran, how long each took, and what the models and tools did. */
function RunRow({ run, index }: { run: Execution; index: number }) {
  const stages = run.nodes.filter(n => STAGE[n.name])
  const total = stages.reduce((sum, n) => sum + (n.duration_ms ?? 0), 0) || 1
  return <li className={`tl-run ${run.status}`}>
    <div className="tl-run-head">
      <strong>Run {index + 1}</strong>
      <span className="hint">{new Date(run.started_at).toLocaleString()}</span>
      <span className={`tl-state ${run.status}`}>{RUN_STATUS[run.status] ?? words(run.status)}</span>
      <span className="hint">{duration(run.duration_ms)}</span>
    </div>
    <div className="tl-bar" role="img" aria-label={stages.map(n => `${STAGE[n.name]} ${duration(n.duration_ms)} ${n.status}`).join(', ')}>
      {stages.map(n => <span key={n.trace_id} className={`tl-seg ${n.status}`} style={{ flexGrow: Math.max((n.duration_ms ?? 0) / total, 0.04) }}
        title={`${STAGE[n.name]}: ${duration(n.duration_ms)}, ${n.status}`}>{STAGE[n.name]}<em>{duration(n.duration_ms)}</em></span>)}
    </div>
    <p className="tl-run-facts">
      {run.usage.calls ? <>{num(run.usage.calls)} model call{run.usage.calls === 1 ? '' : 's'}{run.usage.failed ? ` (${run.usage.failed} failed)` : ''} · {num(run.usage.input_tokens)} in / {num(run.usage.output_tokens)} out tokens · about {usd(run.usage.estimated_usd)}</> : 'No model calls'}
      {run.tool_calls > 0 && <> · {num(run.tool_calls)} tool calls{run.tool_calls_refused ? `, ${run.tool_calls_refused} refused` : ''}</>}
    </p>
    {run.versions.length > 0 && <p className="tl-versions">{run.versions.map(v => <span key={`${v.step}-${v.model}-${v.prompt_version}`} className="tl-chip">{v.label}: {v.model ?? 'model not recorded'}{v.prompt_version ? `, ${v.prompt_version}` : ''} ×{v.calls}</span>)}</p>}
    {run.errors.length > 0 && <ul className="tl-errors">{run.errors.map(e => <li key={e.trace_id}><b>{words(e.name)}</b> {e.status}: {e.error ?? 'no message recorded'}</li>)}</ul>}
  </li>
}

export function TimelineView({ assessmentId, status, onOpenTrace }: { assessmentId: string; status: string; onOpenTrace: () => void }) {
  const [data, setData] = useState<Timeline | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let disposed = false
    const load = () => request<Timeline>(`/assessments/${assessmentId}/timeline`).then(t => { if (!disposed) { setData(t); setError('') } }).catch(e => { if (!disposed) setError((e as Error).message) })
    void load()
    const timer = window.setInterval(() => void load(), status === 'running' ? 3000 : 15000)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [assessmentId, status])

  if (!data) return <section className="view"><h2>Timeline &amp; cost</h2>{error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}</section>
  const t = data.totals
  const others = Object.entries(data.other_records.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.name]: (acc[r.name] ?? 0) + 1 }), {}))
  const refusedTools = Object.entries(data.refused_by_tool)
  const verdicts = Object.entries(data.validation.second_check)
  return <section className="view timeline-view">
    <h2>Timeline &amp; cost</h2>
    <p className="lead">Every time the workflow ran for this report: which stages it went through, how long they took, what the models used and cost, and what went wrong. Open <button className="text-button" onClick={onOpenTrace}>Trace</button> for each step's full input and output.</p>
    {error && <p className="error">{error}</p>}

    <section className="panel"><dl className="tl-totals">
      <div><dt>Workflow runs</dt><dd>{num(t.executions)}</dd><span className="hint">{duration(t.workflow_ms)} in total</span></div>
      <div><dt>Model calls</dt><dd>{num(t.model_calls)}</dd><span className="hint">{t.model_calls_failed ? `${t.model_calls_failed} failed` : 'none failed'}</span></div>
      <div><dt>Tokens</dt><dd>{num(t.input_tokens + t.output_tokens)}</dd><span className="hint">{num(t.input_tokens)} in, {num(t.output_tokens)} out</span></div>
      <div><dt>Estimated cost</dt><dd>{usd(t.estimated_usd)}</dd><span className="hint">list prices, all runs</span></div>
      <div><dt>Investigator tool calls</dt><dd>{num(t.tool_calls)}</dd><span className="hint">{num(t.tool_calls_refused)} refused by the checks</span></div>
      <div><dt>Errors</dt><dd>{num(t.errors)}</dd><span className="hint">counted where each started</span></div>
    </dl></section>

    <section className="panel"><h3>Runs</h3>
      {data.executions.length === 0 ? <p className="muted">Run the workflow to see its stages here.</p> : <ol className="tl-runs">{data.executions.map((run, i) => <RunRow key={run.trace_id} run={run} index={i}/>)}</ol>}
    </section>

    <section className="panel"><h3>Model use by step</h3>
      {data.by_model_step.length === 0 ? <p className="muted">No model calls yet.</p> : <table className="map-table tl-table"><thead><tr><th>Step</th><th>Calls</th><th>Input tokens</th><th>Output tokens</th><th>Estimated cost</th><th>Models and prompt versions</th></tr></thead><tbody>
        {data.by_model_step.map(s => <tr key={s.name}><td>{s.label}</td><td>{num(s.calls)}{s.failed ? <span className="hint"> ({s.failed} failed)</span> : null}</td><td>{num(s.input_tokens)}</td><td>{num(s.output_tokens)}</td><td>{usd(s.estimated_usd)}</td>
          <td>{Object.keys(s.models).join(', ')}<br/><span className="hint">{Object.entries(s.prompt_versions).map(([v, n]) => `${v} (${n})`).join(', ')}</span></td></tr>)}
      </tbody></table>}
      <p className="hint">{data.pricing_basis}</p>
    </section>

    <section className="panel"><h3>What the checks caught</h3>
      {refusedTools.length === 0 ? <p className="muted">No investigator tool call has been refused.</p> : <>
        <p>Tool calls refused across all runs, by tool: {refusedTools.map(([name, n]) => `${words(name)} ${n}`).join(', ')}.</p></>}
      {data.validation.round !== undefined && <><h4 className="sub-head">Latest investigation round ({data.validation.round})</h4>
        {data.validation.refused_calls.length === 0 ? <p className="muted">No refused calls in this round.</p> : <ul className="tl-refusals">{data.validation.refused_calls.map((c, i) => <li key={i}><b>Turn {c.turn}, {words(c.tool)}</b> {c.status === 'not_run' ? 'not run' : 'refused'}: {c.reason}</li>)}</ul>}
        <p>Second check on the current case: {verdicts.length ? verdicts.map(([v, n]) => `${n} ${words(v).toLowerCase()}`).join(', ') : 'no verdicts recorded'}.</p></>}
    </section>

    {data.errors.length > 0 && <section className="panel"><h3>Errors</h3><ul className="tl-errors">{data.errors.map(e => <li key={e.trace_id}><span className="hint">{new Date(e.started_at).toLocaleString()}</span> <b>{words(e.name)}</b> {e.status}: {e.error ?? 'no message recorded'}</li>)}</ul></section>}

    {others.length > 0 && <details className="tech"><summary>Other records ({data.other_records.length})</summary>
      <p className="hint">Steps outside the workflow runs: uploads, searches, source annotations, review decisions, recalculations and dossier exports.</p>
      <ul className="inv-plain">{others.map(([name, n]) => <li key={name}>{words(name)}: {n}</li>)}</ul></details>}
  </section>
}
