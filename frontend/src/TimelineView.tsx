import { useEffect, useState } from 'react'
import { request } from './api'
import type { Health } from './model'

type Node = { trace_id: string; name: string; status: string; started_at: string; ended_at: string | null; duration_ms: number | null; error: string | null }
type Failure = { trace_id: string; name: string; category: string; status: string; error: string | null; started_at: string; execution_id: string }
// Model calls, tokens and cost are also in the response (the dossier keeps them), but this page leaves them to
// the LiteLLM portal, which shows each call with its request and answer (design decisions §14).
type Execution = { trace_id: string; status: string; started_at: string; ended_at: string | null; duration_ms: number | null; nodes: Node[]; stages: string[]
  tool_calls: number; tool_calls_refused: number; refused_by_tool: Record<string, number>; errors: Failure[]; error_count: number }
type Timeline = {
  totals: { tool_calls: number; tool_calls_refused: number; executions: number; errors: number; workflow_ms: number }
  refused_by_tool: Record<string, number>; executions: Execution[]; errors: Failure[]
  other_records: { trace_id: string; name: string; category: string; status: string; started_at: string; duration_ms: number | null }[]
  validation: { round?: number; refused_calls: { turn: number; tool: string; status: string; reason: string }[]; second_check: Record<string, number> }
}

const STAGE: Record<string, string> = {
  ingest_report: 'Ingest', prepare_evidence: 'Extract', map_and_review_coverage: 'Coverage', investigate_income: 'Investigate',
  human_review: 'Review', calculate_and_report: 'Calculate',
}
const words = (name: string) => { const t = name.replaceAll('_', ' ').replaceAll('.', ' · '); return t.charAt(0).toUpperCase() + t.slice(1) }
const num = (n: number) => n.toLocaleString('en-MY')

function duration(ms: number | null) {
  if (ms === null) return 'still running'
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`
  return `${Math.floor(ms / 3_600_000)} h ${Math.round((ms % 3_600_000) / 60_000)} min`
}

const RUN_STATUS: Record<string, string> = { completed: 'Completed', paused: 'Paused for review', failed: 'Failed', blocked: 'Blocked', interrupted: 'Interrupted', running: 'Running' }

/** One workflow run: which stages ran, how long each took, and what the tools did. */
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
    {run.tool_calls > 0 && <p className="tl-run-facts">{num(run.tool_calls)} investigator tool calls{run.tool_calls_refused ? `, ${run.tool_calls_refused} refused` : ''}</p>}
    {run.errors.length > 0 && <ul className="tl-errors">{run.errors.map(e => <li key={e.trace_id}><b>{words(e.name)}</b> {e.status}: {e.error ?? 'no message recorded'}</li>)}</ul>}
  </li>
}

/** Where this report's model calls are: the gateway's request log, searched by the report's ID (the gateway
 *  session), and its spend per tag. Says why when the gateway is stopped or has no database. */
function GatewayPanel({ assessmentId, health }: { assessmentId: string; health: Health | null }) {
  const portal = health?.gateway_portal_url
  return <section className="panel"><h3>Model calls and cost</h3>
    {!health?.gateway_reachable ? <p className="muted">The model gateway is not running, so its request log cannot be opened. Start it with <code>.\scripts\start-gateway.ps1</code>, then reload this page.</p>
      : !health.gateway_database ? <p className="muted">The model gateway is running without its database (Docker was not running when it started), so it keeps no request log or spend. Start Docker and restart the gateway to keep them.</p>
      : <>
        <p>Every model call for this report, with its request, answer, tokens, time and cost, is in the LiteLLM portal. <a href={`${portal}/logs`} target="_blank" rel="noreferrer">Open the request log ↗</a> and search for this report's ID. The cost per report is under Usage, by the tag <code>assessment:{assessmentId}</code>.</p>
        <p className="hint">Report ID <code>{assessmentId}</code>. Sign in to the portal with the user name admin and LITELLM_MASTER_KEY as the password.</p>
      </>}
  </section>
}

export function TimelineView({ assessmentId, status, health, onOpenTrace }: { assessmentId: string; status: string; health: Health | null; onOpenTrace: () => void }) {
  const [data, setData] = useState<Timeline | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let disposed = false
    const load = () => request<Timeline>(`/assessments/${assessmentId}/timeline`).then(t => { if (!disposed) { setData(t); setError('') } }).catch(e => { if (!disposed) setError((e as Error).message) })
    void load()
    const timer = window.setInterval(() => void load(), status === 'running' ? 3000 : 15000)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [assessmentId, status])

  if (!data) return <section className="view"><h2>Timeline</h2>{error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}</section>
  const t = data.totals
  const others = Object.entries(data.other_records.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.name]: (acc[r.name] ?? 0) + 1 }), {}))
  const refusedTools = Object.entries(data.refused_by_tool)
  const verdicts = Object.entries(data.validation.second_check)
  return <section className="view timeline-view">
    <h2>Timeline</h2>
    <p className="lead">Every time the workflow ran for this report: which stages it went through, how long they took, what the checks caught, and what went wrong. Open <button className="text-button" onClick={onOpenTrace}>Trace</button> for each step's full input and output; the model calls themselves are in the LiteLLM portal.</p>
    {error && <p className="error">{error}</p>}

    <section className="panel"><dl className="tl-totals">
      <div><dt>Workflow runs</dt><dd>{num(t.executions)}</dd><span className="hint">{duration(t.workflow_ms)} in total</span></div>
      <div><dt>Investigator tool calls</dt><dd>{num(t.tool_calls)}</dd><span className="hint">{num(t.tool_calls_refused)} refused by the checks</span></div>
      <div><dt>Errors</dt><dd>{num(t.errors)}</dd><span className="hint">counted where each started</span></div>
    </dl></section>

    <section className="panel"><h3>Runs</h3>
      {data.executions.length === 0 ? <p className="muted">Run the workflow to see its stages here.</p> : <ol className="tl-runs">{data.executions.map((run, i) => <RunRow key={run.trace_id} run={run} index={i}/>)}</ol>}
    </section>

    <GatewayPanel assessmentId={assessmentId} health={health}/>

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
