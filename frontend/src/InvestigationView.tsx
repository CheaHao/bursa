import { useEffect, useState } from 'react'
import { request } from './api'
import { useModelName } from './model'

type Rec = { id: string; status: string; [key: string]: unknown }
type Session = { id: string; round: number; status: string; paused_reason: string | null; turns: number; summary: string | null; instruction: string | null }
type Call = { id: string; turn: number; name: string; status: string; input: Record<string, unknown>; output_preview: string | null }
type Check = { verdict: 'agree' | 'disagree' | 'cannot_tell' | 'not_checked'; reason: string; suggested_policy_id: string | null; suggested_policy_title: string | null; model?: string }
type Use = { as: 'denominator' | 'classification'; id: string; component?: string; policy_id?: string; policy_title?: string; factor?: string; status?: string
  review_reason?: string | null; evidence_ids?: string[]; second_check?: Check | null
  changed_by?: string | null; change_note?: string | null; replaces?: string | null; original_policy_title?: string | null; original_rationale?: string | null; original_check?: Check | null }
type Figure = { id: string; label: string; amount: string; currency: string; unit: string; period: string; scope: string; role: string; source_kind?: string; company_label?: string
  value_page: number; value_evidence_id: string; rationale: string; uses: Use[] }
type SecondCheckRun = { status: 'completed' | 'failed' | 'skipped'; model?: string; checked?: number; flagged?: string[]; changed?: { from: string; to: string }[]; not_checked?: string[]; error?: string; reason?: string }
type Provisional = {
  numerator: string; denominator: string; ratio_percent: string | null; below_5_percent: boolean | null
  complete?: boolean; ratio_bounds_percent?: { at_least: string; at_most: string } | null
  ratio_percent_if_pending_confirmed?: string | null; disclosure_differences?: string[]
  unresolved_classifications: { fact_id: string; policy_id: string; reason: string }[]
  unclassified_facts: string[]; conflicting_classifications?: string[]; open_questions: string[]; open_contradictions: string[]; issues: string[]
  not_counted?: { id: string; kind: string; fact_id: string; label: string; source: string }[]
  left_out_of_total?: string[]; total_income_differences?: { fact_id: string; stated: string; audited_parts: string; difference: string }[]
  company_disclosure_pages?: number[]; compared_with_disclosure?: boolean; disclosure_not_recorded?: Record<string, number[]>
  non_compliant_comparison?: { declared_fact_ids: string[]; declared: string; found: string; difference: string; direction: 'matches' | 'company_declares_less' | 'company_declares_more'; found_settled?: string; difference_settled?: string; awaiting_decision_fact_ids?: string[] } | null
}
export type InvestigationSummary = {
  sessions: Session[]; latest: Session | null; records: Record<string, Rec[]>; stale_records: number
  figures: Figure[]; second_check?: SecondCheckRun | null; provisional: Provisional | null; tool_calls: Call[]; policy_set: string
}

const SESSION_TEXT: Record<string, string> = {
  running: 'Investigating', ready_for_review: 'Ready for your review', needs_evidence: 'Waiting for evidence',
  paused_turn_limit: 'Stopped at turn limit', paused_no_action: 'Stopped without an action', paused_refused: 'Stopped: calls refused',
}
export const sessionText = (status?: string) => status ? SESSION_TEXT[status] ?? status.replaceAll('_', ' ') : null

const DISCLOSURE_PART: Record<string, string> = { total: 'its stated group total income', non_compliant: 'its declared non-compliant income' }
const NEXT_STEP: Record<string, string> = {
  running: '{model} is reading the report. This page updates as it works.',
  ready_for_review: '{model} has finished. Check each figure against its page in the PDF, then accept or send it back with a note from the Overview page.',
  needs_evidence: '{model} needs information the report does not contain. See “Still open” below; send it back with a note if you can supply it.',
  paused_turn_limit: '{model} used all its turns before finishing. Review what it found, or send it back with a note to continue.',
  paused_no_action: '{model} stopped without choosing an action. Send it back with a note to try again.',
  paused_refused: '{model} kept making calls that were refused, so it was stopped. Review what it found, or send it back with a note.',
}
const SOURCE: Record<string, string> = { financial_statements: 'Audited statement', notes: 'Audited note', other: 'Elsewhere in the report (not audited)' }
const FROM: Record<string, string> = { company_shariah_disclosure: 'the company’s own Shariah disclosure', other: 'outside the audited accounts', not_recorded: 'a source that was not recorded' }
const COMPONENT: Record<string, string> = { revenue: 'revenue', other_income: 'other income', share_of_profit: 'share of profit' }
const UNIT: Record<string, string> = { units: 'RM', thousands: "RM'000", millions: 'RM million', billions: 'RM billion' }
const s = (v: unknown) => (v == null ? '' : String(v))
const num = (v: string) => Number(v).toLocaleString('en-MY', { maximumFractionDigits: 2 })
function rm(value: string) {
  const n = Number(value)
  return Math.abs(n) >= 1e6 ? `RM ${(n / 1e6).toLocaleString('en-MY', { maximumFractionDigits: 1 })} million` : `RM ${n.toLocaleString('en-MY')}`
}

/** Long model text, one sentence per line: split after . : ! ? when the next sentence starts with a capital, a quote or a bracket. */
function Sentences({ text }: { text: string }) {
  const parts = text.split(/(?<=[.:!?])\s+(?=[A-Z“"(])/).map(x => x.trim()).filter(Boolean)
  return parts.length < 2 ? <p className="inv-text">{text}</p> : <ul className="inv-sentences">{parts.map((x, i) => <li key={i}>{x}</li>)}</ul>
}

function Source({ id, onOpen, label = 'Show in PDF' }: { id: unknown; onOpen: (id: string) => void; label?: string }) {
  if (typeof id !== 'string' || !id) return null
  return <button className="text-button small" title={`Evidence ID ${id}`} onClick={() => onOpen(id)}>{label}</button>
}

function UseTag({ use }: { use: Use }) {
  if (use.as === 'denominator') return <span className={`inv-use ${use.status === 'needs_review' ? 'inv-use-review' : 'inv-use-total'}`}>Total income: {COMPONENT[use.component ?? ''] ?? use.component}</span>
  const factor = Number(use.factor ?? 0)
  if (use.status === 'needs_review') return <span className="inv-use inv-use-review">Needs your decision: {use.policy_title} × {use.factor}</span>
  if (factor === 0) return <span className="inv-use inv-use-ok">Permissible</span>
  return <span className="inv-use inv-use-bad">Non-compliant: {use.policy_title}{factor !== 1 ? ` × ${use.factor}` : ''}</span>
}

/** One proposal with the second check's verdict and, for a classification, the evidence it rests on. */
function UseLine({ use, onOpen }: { use: Use; onOpen: (id: string) => void }) {
  const model = useModelName()
  const check = use.second_check
  return <div className="inv-use-line">
    <UseTag use={use}/>
    {use.changed_by === 'second_check' && <span className="inv-changed" title={use.original_rationale ? `${model}’s original reason: ${use.original_rationale}` : undefined}>
      <b>Changed by the second check</b>, was: {use.original_policy_title}. {use.original_check?.reason}
    </span>}
    {check && <span className={`inv-check inv-check-${check.verdict}`}>
      {check.verdict === 'agree' ? 'Second check agrees' : check.verdict === 'disagree' ? 'Second check disagrees' : check.verdict === 'cannot_tell' ? 'Second check can’t tell' : 'Not checked'}
      {check.verdict !== 'agree' && <>: {check.reason}{check.suggested_policy_title ? ` Suggests: ${check.suggested_policy_title}.` : ''}</>}
    </span>}
    {use.status === 'needs_review' && use.review_reason && !check?.reason?.length && <span className="hint">{use.review_reason}</span>}
    {use.as === 'classification' && use.evidence_ids?.[0] && <Source id={use.evidence_ids[0]} onOpen={onOpen} label="Why"/>}
  </div>
}

export function InvestigationView({ assessmentId, status, onOpenEvidence }: { assessmentId: string; status: string; onOpenEvidence: (id: string) => void }) {
  const model = useModelName()
  const [data, setData] = useState<InvestigationSummary | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let disposed = false
    const load = () => request<InvestigationSummary>(`/assessments/${assessmentId}/investigation`)
      .then(d => { if (!disposed) { setData(d); setError('') } }).catch(e => { if (!disposed) setError((e as Error).message) })
    void load()
    const timer = status === 'running' ? window.setInterval(() => void load(), 2000) : undefined
    return () => { disposed = true; if (timer) window.clearInterval(timer) }
  }, [assessmentId, status])

  if (error) return <section className="view"><h2>Investigation</h2><p className="error">{error}</p></section>
  if (!data) return <section className="view"><h2>Investigation</h2><p className="muted">Loading…</p></section>
  const latest = data.latest
  if (!latest) return <section className="view"><h2>Investigation</h2><p className="muted">Not started. {model} investigates after it has reviewed the report.</p></section>

  const r = (kind: string) => data.records[kind] ?? []
  data.figures ??= []
  const label = (id: unknown) => s(data.figures.find(f => f.id === id)?.label ?? r('income_fact').find(f => f.id === id)?.label) || s(id)
  const p = data.provisional
  const questions = r('question').filter(q => q.status === 'open')
  const drafts = r('clarification')
  const unclassified = (p?.unclassified_facts ?? []).map(label)
  const conflicts = (p?.conflicting_classifications ?? []).map(label)
  const withdrawn = r('income_fact').filter(f => f.status === 'withdrawn')
  const refused = data.tool_calls.filter(c => c.status === 'rejected').length
  const notRun = data.tool_calls.filter(c => c.status === 'not_run').length
  const audited = data.figures.filter(f => f.source_kind !== 'company_shariah_disclosure')
  const disclosed = data.figures.filter(f => f.source_kind === 'company_shariah_disclosure')
  const checks = r('disclosure_check')
  const differs = checks.filter(c => c.status === 'differs')
  const sc = data.second_check
  const changedUses = audited.flatMap(f => f.uses.filter(u => u.changed_by === 'second_check').map(u => ({ figure: f, use: u })))
  const notCounted = p?.not_counted ?? []
  const leftOut = (p?.left_out_of_total ?? []).filter(id => !questions.some(q => (q.fact_ids as string[] | undefined)?.includes(id)))
  const totalGaps = p?.total_income_differences ?? []
  const nc = p?.non_compliant_comparison && p.non_compliant_comparison.direction !== 'matches' ? p.non_compliant_comparison : null
  const ncWaiting = nc?.awaiting_decision_fact_ids ?? []
  const notCompared = (p?.company_disclosure_pages?.length ?? 0) > 0 && !p?.compared_with_disclosure && !questions.some(q => q.about_disclosure)
  const openCount = (nc ? 1 : 0) + notCounted.length + leftOut.length + totalGaps.length + (notCompared ? 1 : 0) + changedUses.length + (p?.disclosure_differences?.length ?? 0) + conflicts.length + questions.length + (p?.unresolved_classifications.length ?? 0) + (p?.open_contradictions.length ?? 0) + unclassified.length
  const bounds = p?.ratio_percent == null ? p?.ratio_bounds_percent ?? null : null
  const pct = (v: string) => `${Number(v).toLocaleString('en-MY', { maximumFractionDigits: 2 })}%`

  const ratioLines: string[] = !p ? [] : bounds
    ? [`No ratio yet: ${unclassified.length} figure${unclassified.length === 1 ? ' is' : 's are'} not classified (${unclassified.join('; ')}).`,
       `Classified items alone give ${pct(bounds.at_least)}. If every unclassified or undecided item were non-compliant, it would be ${pct(bounds.at_most)}.`,
       p.below_5_percent === true ? 'Below 5% even in the worst case.' : p.below_5_percent === false ? 'Already 5% or more from classified items alone.' : 'Whether it is below 5% depends on the unclassified items.']
    : p.ratio_percent != null
    ? [`${rm(p.numerator)} non-compliant income out of ${rm(p.denominator)} group total income. The limit is below 5%.`,
       ...(p.ratio_percent_if_pending_confirmed ? [`The higher figure counts the ${p.unresolved_classifications.length} item(s) waiting for your decision as proposed.`] : []),
       'These are proposals, not yet checked by you.']
    : [`No ratio yet: ${p.issues[0] ?? 'figures are missing.'}`]

  return <section className="view investigation">
    <div className="panel-head"><h2>Investigation</h2><span className={`status ${latest.status}`}>{sessionText(latest.status)}</span></div>
    {NEXT_STEP[latest.status] && <p className="lead">{NEXT_STEP[latest.status].replace('{model}', model)}</p>}

    {latest.paused_reason && <section className="inv-block"><h3>Why {model} stopped</h3><Sentences text={latest.paused_reason}/></section>}

    {p && <section className="inv-block inv-ratio">
      <h3>{bounds ? 'Possible range of the ratio' : 'Provisional ratio'}</h3>
      <p className="inv-ratio-value">{p.ratio_percent == null
        ? bounds ? `${pct(bounds.at_least)} – ${pct(bounds.at_most)}` : '—'
        : p.ratio_percent_if_pending_confirmed ? `${pct(p.ratio_percent)} – ${pct(p.ratio_percent_if_pending_confirmed)}` : pct(p.ratio_percent)}</p>
      <p className="inv-ratio-label">{bounds ? 'Incomplete, ' : ''}not a screening result</p>
      <ul className="inv-sentences">{ratioLines.map(line => <li key={line}>{line}</li>)}</ul>
    </section>}

    {sc && <section className="inv-block"><h3>Second check</h3><p className={`inv-second ${sc.status}`}>{sc.status === 'completed'
      ? <>{sc.model}: {(sc.changed ?? []).length || (sc.flagged ?? []).length
          ? [(sc.changed ?? []).length ? `changed ${sc.changed!.length}` : '', (sc.flagged ?? []).length ? `questioned ${sc.flagged!.length}` : ''].filter(Boolean).join(' and ') + ` of ${sc.checked} proposals. Check the items marked below.`
          : `agreed with all ${sc.checked} proposals.`}</>
      : sc.status === 'failed' ? <>Did not run ({sc.error}). Proposals are unchanged.</> : <>Skipped: {sc.reason}</>}</p></section>}

    {latest.summary && <details className="inv-block inv-summary"><summary>{model}’s summary</summary><Sentences text={latest.summary}/></details>}

    <section className="inv-block">
      <h3>Figures used</h3>
      {audited.length ? <div className="inv-figs">{audited.map(f => <article key={f.id} className="inv-fig" aria-label={f.label}>
        <header className="inv-fig-head">
          <h4>{f.label}{f.role === 'total' && <span className="hint"> (reported total)</span>}</h4>
          <span className="inv-fig-amount">{num(f.amount)} <span className="hint">{UNIT[f.unit] ?? f.unit}</span></span>
        </header>
        <p className="fig-meta"><span>{f.period}, {f.scope}{f.scope !== 'group' ? ' (check scope)' : ''}</span><span>Page {f.value_page}</span><span>{SOURCE[f.source_kind ?? ''] ?? 'Source not stated'}</span>
          <Source id={f.value_evidence_id} onOpen={onOpenEvidence}/></p>
        {f.uses.length ? <ul className="inv-uses">{f.uses.map(u => <li key={u.id}><UseLine use={u} onOpen={onOpenEvidence}/></li>)}</ul>
          : <p className="muted">{f.role === 'total' ? 'Check figure' : 'Not classified yet'}</p>}
        {questions.filter(q => (q.fact_ids as string[] | undefined)?.includes(f.id)).map(q => <p key={q.id} className="hint inv-covered">Left open by question {q.id}: {s(q.question)}</p>)}
      </article>)}</div> : <p className="muted">No figures proposed yet.</p>}
    </section>

    {disclosed.length > 0 && <section className="inv-block">
      <h3>Company’s own Shariah disclosure</h3>
      <p className="hint">The company’s self-report, used only as a cross-check: it can make the screening stricter, never looser.</p>
      <div className="inv-figs">{disclosed.map(f => { const check = checks.find(c => c.disclosure_fact_id === f.id); return <article key={f.id} className="inv-fig" aria-label={f.label}>
        <header className="inv-fig-head"><h4>{f.label}</h4><span className="inv-fig-amount">{num(f.amount)} <span className="hint">{UNIT[f.unit] ?? f.unit}</span></span></header>
        <p className="fig-meta"><span>Company says: {s(f.company_label).replaceAll('_', ' ').replace('not stated', '—')}</span><span>Page {f.value_page}</span><Source id={f.value_evidence_id} onOpen={onOpenEvidence}/></p>
        <p className="inv-compare">{!check ? <span className="muted">Not compared with the audited figures</span> : check.status === 'matched'
          ? <span className="inv-use inv-use-ok">Matches {label(check.audited_fact_id)}</span>
          : <span className="inv-use inv-use-bad">Differs from {label(check.audited_fact_id)} by RM {num(s(check.difference))}</span>}</p>
      </article> })}</div>
    </section>}

    <section className="inv-block">
      <h3>Still open{openCount ? ` (${openCount})` : ''}</h3>
      {openCount === 0 && !drafts.length ? <p className="muted">Nothing open.</p> : <ul className="inv-open">
        {notCounted.map(n => <li key={n.id} className="inv-conflict"><b>“{n.label}” is left out of the ratio</b>
          <span className="hint">It comes from {FROM[n.source] ?? n.source}. Only audited figures count; the same amount should be taken from the audited statements or notes.</span></li>)}
        {nc && <li className="inv-conflict"><b>{nc.direction === 'company_declares_more'
            ? `The company declares more non-compliant income than ${model} found`
            : ncWaiting.length && Number(nc.difference_settled ?? nc.difference) <= 0
              ? 'The company may declare less non-compliant income, depending on a decision still open'
              : 'The company declares less non-compliant income than the audited figures show'}</b>
          <span className="hint">The company declares {rm(nc.declared)}. {ncWaiting.length
            ? <>The audited figures with settled classifications come to {rm(nc.found_settled ?? nc.found)}, and {rm(nc.found)} if {ncWaiting.map(label).join(', ')} {ncWaiting.length === 1 ? 'is' : 'are'} confirmed as non-compliant.</>
            : <>The audited figures classified as non-compliant come to {rm(nc.found)}.</>}
            {nc.direction === 'company_declares_less' ? ' It may be under-declaring, or one of the classifications may be wrong: check the items counted.' : ' An audited non-compliant line may be missing, unclassified or classified as permissible.'}</span></li>}
        {totalGaps.map(g => <li key={g.fact_id} className="inv-conflict"><b>Total income does not match the company’s own figure</b>
          <span className="hint">The company states {rm(g.stated)}; the audited parts add up to {rm(g.audited_parts)}. An income line may be missing or counted twice.</span></li>)}
        {leftOut.map(id => <li key={id}><b>“{label(id)}” is income but not in group total income</b><span className="hint">Nothing explains why it is left out.</span></li>)}
        {notCompared && <li><b>Not compared with the company’s own Shariah disclosure</b>
          <span className="hint">It is on page {p!.company_disclosure_pages!.join(', ')}. Its figures should be checked against the audited ones.
            {Object.entries(p!.disclosure_not_recorded ?? {}).map(([part, pages]) => ` Not recorded: ${DISCLOSURE_PART[part] ?? part} (page ${pages.join(', ')}).`).join('')}</span></li>}
        {conflicts.map(c => <li key={c} className="inv-conflict"><b>“{c}” has two classifications</b><span className="hint">They disagree, so no ratio is calculated. Decide which is right.</span></li>)}
        {changedUses.map(({ figure, use }) => <li key={use.id} className="inv-changed-item"><b>The second check changed “{figure.label}” from {use.original_policy_title} to {use.policy_title}</b>
          <span className="hint">{use.original_check?.reason} Accept the change or restore the original when you review.</span></li>)}
        {differs.map(c => <li key={c.id} className="inv-conflict"><b>The company’s figure differs from the audited one</b><span className="hint">{s(c.disclosure_label)}: RM {num(s(c.disclosed))} disclosed, RM {num(s(c.audited))} audited.</span></li>)}
        {questions.map(q => <li key={q.id}><b>{s(q.question)}</b><span className="hint">{s(q.why_it_matters)}</span></li>)}
        {p?.unresolved_classifications.map(u => <li key={u.fact_id}><b>Decide how to treat “{label(u.fact_id)}”</b><span className="hint">{u.reason}</span></li>)}
        {unclassified.length > 0 && <li><b>Not classified: {unclassified.join('; ')}</b><span className="hint">Left out of the ratio until classified.</span></li>}
        {p?.open_contradictions.map(id => { const x = r('contradiction').find(c => c.id === id); return <li key={id}><b>Figures disagree</b><span className="hint">{s(x?.description)}</span></li> })}
        {drafts.map(m => <li key={m.id} className="inv-draft"><b>Draft question for {s(m.addressed_to)} — not sent</b><span>{s(m.question)}</span></li>)}
      </ul>}
      {p && p.issues.length > 0 && p.ratio_percent != null && <><h4 className="inv-issues-head">Notes from the calculation</h4><ul className="inv-issues">{p.issues.map(i => <li key={i}>{i}</li>)}</ul></>}
    </section>
    <details className="tech inv-details"><summary>How {model} got there</summary>
      <p className="hint">Round {latest.round} · {latest.turns} model turns · {data.tool_calls.length} tool calls{refused ? `, ${refused} refused` : ''}{notRun ? `, ${notRun} not run (over 5 in a turn)` : ''} · policy set {data.policy_set}
        {latest.instruction && <><br/>Your note for this round: “{latest.instruction}”</>}
        {data.stale_records > 0 && <><br/>{data.stale_records} proposals from an older extraction are hidden.</>}</p>

      {r('reference_link').length > 0 && <><h4>References followed</h4><ul className="inv-plain">{r('reference_link').map(l => <li key={l.id}>
        “{s(l.reference_text)}”: page {s(l.source_page)} → page {s(l.destination_page)} ({s(l.status)}). <Source id={l.destination_evidence_id} onOpen={onOpenEvidence} label="Show destination"/></li>)}</ul></>}

      {r('reconciliation').length > 0 && <><h4>Totals checked</h4><ul className="inv-plain">{r('reconciliation').map(x => <li key={x.id}>
        {label(x.total_fact_id)} against {(x.component_fact_ids as string[]).map(label).join(' + ')}: {x.status === 'matched' ? 'adds up' : `${s(x.status).replaceAll('_', ' ')}, difference RM ${num(s(x.difference))}`}</li>)}</ul></>}

      {r('contradiction').length > 0 && <><h4>Disagreements found</h4><ul className="inv-plain">{r('contradiction').map(x => <li key={x.id}>
        {s(x.description)} {x.resolution != null ? <>Resolved: {s(x.resolution)}</> : <b>Still open.</b>}</li>)}</ul></>}

      {withdrawn.length > 0 && <><h4>Withdrawn figures</h4><ul className="inv-plain">{withdrawn.map(f => <li key={f.id}>{s(f.label)} ({num(s(f.amount))}): {s(f.withdrawn_reason)}</li>)}</ul></>}

      <h4>Tool calls</h4>
      <ol className="inv-calls">{data.tool_calls.map(c => <li key={c.id} className={`inv-call-${c.status}`}>
        <span className="hint">Turn {c.turn}</span> <b>{c.name.replaceAll('_', ' ')}</b>{c.status !== 'done' && <span className="inv-chip"> {c.status.replaceAll('_', ' ')}</span>}
        <code>{JSON.stringify(c.input)}</code>
        {c.output_preview && <code className="inv-output">{c.output_preview}</code>}
      </li>)}</ol>
    </details>
  </section>
}
