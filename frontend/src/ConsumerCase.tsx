import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { request } from './api'
import { ProgressBanner } from './Views'
import type { Progress } from './Views'
import type { Evidence } from './evidence-types'
import { dossierUrl } from './LedgerView'
import type { Alloc, Decision, Item, LFact, LTreatment, Ledger, Policy, Result, Values } from './LedgerView'
import { SumTable, Tag, toneOf } from './cards'
import type { SumRow } from './cards'
import './consumer.css'

/* The Consumer page: one report, the answer at the top, then tabs. Plain words only; the Admin views keep
   every technical detail (IDs, revisions, fingerprints, traces). Nothing here decides anything itself:
   each button records the same ledger decision the Admin view records. */

export type CaseInfo = {
  id: string; status: string; stage: string; review_round: number; error: string | null
  metadata: { issuer: string; fiscal_year_end: string }
  pending_review: { message: string } | null
  result: { screening_result: string; message: string; calculation_version?: number } | null
}
type Tab = 'result' | 'figures' | 'questions' | 'find'

/** Plain status words, used in the report list and the top bar. */
export const PLAIN_STATUS: Record<string, string> = {
  uploaded: 'Not started', running: 'Working…', ready_for_review: 'Needs your check', completed: 'Finished',
  needs_configuration: 'Paused', failed: 'Stopped (error)', interrupted: 'Stopped',
}
const STAGE: Record<string, string> = {
  ingest_report: 'Saving the file', prepare_evidence: 'Reading the pages', map_and_review_coverage: 'The AI is going through the report',
  investigate_income: 'The AI is looking for the income figures', human_review: 'Waiting for your check', calculate_and_report: 'Working out the result',
}
const VERDICT: Record<string, { word: string; tone: string }> = {
  passes_business_income_screen: { word: 'Passes', tone: 'pass' },
  fails_business_income_screen: { word: 'Fails', tone: 'fail' },
  insufficient_evidence: { word: 'Not enough information', tone: 'unknown' },
}
const PART: Record<string, string> = { revenue: 'Revenue', other_income: 'Other income', share_of_profit: 'Share of profit from associates and joint ventures' }
const UNIT: Record<string, string> = { units: 'RM', thousands: "RM'000", millions: 'RM million', billions: 'RM billion' }
const SHIFT: Record<string, number> = { units: 0, thousands: 3, millions: 6, billions: 9 }
const CHECK: Record<string, string> = {
  coverage: 'Some pages were not fully read',
  declared_more: 'The company reports more non-allowed income than the figures show',
  total_differs: "The company's own total income figure is different",
}

/** Move the decimal point k places (k > 0 multiplies by 10^k), exactly, on the string. */
export function shiftDecimal(value: string, k: number): string {
  const negative = value.startsWith('-')
  const [whole, fraction = ''] = (negative ? value.slice(1) : value).split('.')
  let digits = whole + fraction
  let point = whole.length + k
  if (point < 0) { digits = '0'.repeat(-point) + digits; point = 0 }
  if (point > digits.length) digits += '0'.repeat(point - digits.length)
  const head = digits.slice(0, point).replace(/^0+(?=\d)/, '') || '0'
  const tail = digits.slice(point).replace(/0+$/, '')
  return `${negative && (head !== '0' || tail) ? '-' : ''}${head}${tail ? `.${tail}` : ''}`
}
/** Exact sum of decimal strings (no floating point). */
export function addDecimals(values: string[]): string {
  const scale = Math.max(0, ...values.map(v => (v.split('.')[1] ?? '').length))
  const total = values.reduce((sum, v) => sum + BigInt(shiftDecimal(v, scale)), 0n)
  return shiftDecimal(total.toString(), -scale)
}
function grouped(value: string) {
  const negative = value.startsWith('-')
  const [whole, fraction] = (negative ? value.slice(1) : value).split('.')
  return `${negative ? '-' : ''}${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}${fraction ? `.${fraction}` : ''}`
}
const ringgit = (value: string | null | undefined, currency?: string | null) =>
  value == null ? '—' : `${!currency || currency === 'MYR' ? 'RM' : currency} ${grouped(shiftDecimal(value, 0))}`
const fullAmount = (v: Values) => ringgit(shiftDecimal(v.amount, SHIFT[v.unit] ?? 0), v.currency)
const percent = (value: string | null | undefined) => value == null ? '—' : `${grouped(shiftDecimal(value, 0))}%`
const shareText = (share: string) => `${shiftDecimal(share, 2)}%`

/** How one part of a figure counts, in plain words. */
function countsText(policy: Policy | undefined, policyId: string) {
  if (!policy) return policyId
  const factor = shiftDecimal(policy.factor, 0)
  if (factor === '0') return `Allowed income (${policy.title.toLowerCase()})`
  if (factor === '1') return `Not allowed: ${policy.title}`
  return `Partly not allowed: ${policy.title}, ${shareText(policy.factor)} of it counts`
}

/** Readable text for an extracted item: table markup (pipes and dashed rules) becomes plain spaced text. */
export function readable(e: Pick<Evidence, 'kind' | 'text'>, limit = 220) {
  const table = e.kind === 'table' || e.text.trimStart().startsWith('|')
  const text = table ? e.text.replace(/\|?\s*-{3,}[-|\s]*/g, ' ').replace(/\|/g, ' ').replace(/\s+/g, ' ').trim() : e.text
  return { table, text: text.length > limit ? `${text.slice(0, limit)}…` : text }
}

type CardState = 'todo' | 'done' | 'unused'
type Editing = { key: string; kind: 'change' | 'reason'; subject: string; action: string; label: string; placeholder?: string }

export function ConsumerCase({ assessment, progress, hasExtraction, busy: appBusy, onStart, onDecide, onOpenEvidence, onSelectEvidence, selectedId }: {
  assessment: CaseInfo; progress: Progress | null; hasExtraction: boolean; busy: boolean
  onStart: () => void; onDecide: (decision: 'accept' | 'investigate', note: string, revision: number | null) => Promise<boolean>
  onOpenEvidence: (id: string) => void; onSelectEvidence: (e: Evidence) => void; selectedId?: string
}) {
  const [ledger, setLedger] = useState<Ledger | null>(null)
  const [tab, setTab] = useState<Tab>('result')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [reason, setReason] = useState('')
  const [values, setValues] = useState<Partial<Values>>({})
  const [parts, setParts] = useState<{ policy_id: string; percent: string }[]>([])
  const [askAgain, setAskAgain] = useState(false)
  const [note, setNote] = useState('')
  const status = assessment.status

  useEffect(() => {
    let disposed = false
    if (!['ready_for_review', 'completed'].includes(status)) { setLedger(null); return }
    void request<Ledger>(`/assessments/${assessment.id}/ledger`).then(l => { if (!disposed) { setLedger(l); setError('') } }).catch(e => { if (!disposed) setError((e as Error).message) })
    return () => { disposed = true }
  }, [assessment.id, status, assessment.review_round, assessment.result?.calculation_version])

  const working = busy || appBusy
  const available = !!ledger?.available && ledger.snapshot.facts.length > 0
  const canEdit = !!ledger?.editable && status !== 'running'

  async function send(decisions: Decision[], editorKey?: string) {
    if (!ledger) return
    setBusy(true); setError('')
    try {
      const next = await request<Ledger>(`/assessments/${assessment.id}/ledger`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ based_on_revision: ledger.revision, decisions }) })
      setLedger(next)
      if (editorKey) setEditing(current => current?.key === editorKey ? null : current)
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  async function saveResult() {
    if (!ledger) return
    setBusy(true); setError('')
    try {
      await request(`/assessments/${assessment.id}/calculate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ based_on_revision: ledger.revision }) })
      setLedger(await request<Ledger>(`/assessments/${assessment.id}/ledger`))
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  async function decide(decision: 'accept' | 'investigate') {
    const done = await onDecide(decision, decision === 'investigate' ? note : '', decision === 'accept' ? ledger?.revision ?? null : null)
    if (done) { setNote(''); setAskAgain(false); setTab('result') }
  }

  // ----- Not ready for checking yet: one plain status card, nothing else. -----
  if (!['ready_for_review', 'completed'].includes(status)) {
    return <section className="view case">
      {status === 'uploaded' && <Banner tone="idle" word="Not started" lead="The report is uploaded. Start when you are ready.">
        <p>The report is read on this computer first. Then the AI looks for the income figures and suggests how each one counts. You check every figure before there is a result.</p>
        <div className="case-actions"><button disabled={working} onClick={onStart}>Read the report</button></div></Banner>}
      {status === 'running' && <Banner tone="idle" word="Working…" lead={STAGE[assessment.stage] ?? 'Working on the report'}>
        {progress ? <ProgressBanner progress={progress}/> : <p>This can take several minutes. You can leave this page open; it updates by itself.</p>}</Banner>}
      {status === 'needs_configuration' && <Banner tone="unknown" word="Paused" lead="The report has been read, but the AI is not set up on this computer.">
        <p>Switch to Admin to see what is missing. When it is fixed, try again.</p>
        <div className="case-actions"><button disabled={working} onClick={onStart}>Try again</button></div></Banner>}
      {['failed', 'interrupted'].includes(status) && <Banner tone="fail" word="Stopped" lead={status === 'failed' ? 'Something went wrong while working on the report.' : 'The work stopped before it finished, for example because the app was closed.'}>
        {assessment.error && <p className="case-quote">{assessment.error}</p>}
        <div className="case-actions"><button disabled={working} onClick={onStart}>Try again</button></div></Banner>}
      {hasExtraction && <FindInReport assessmentId={assessment.id} selectedId={selectedId} onSelect={onSelectEvidence}/>}
    </section>
  }

  if (!ledger) return <section className="view case">{error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>}</section>
  if (!available) return <section className="view case">
    <Banner tone="unknown" word={VERDICT.insufficient_evidence.word} lead="The AI did not find income figures to check.">
      {assessment.pending_review?.message && <p>{assessment.pending_review.message}</p>}
      {assessment.result?.message && <p>{assessment.result.message}</p>}
      {status === 'ready_for_review' && <AskAgain open busy={working} note={note} setNote={setNote} onSend={() => void decide('investigate')} onFinish={() => void decide('accept')}/>}
    </Banner>
    <FindInReport assessmentId={assessment.id} selectedId={selectedId} onSelect={onSelectEvidence}/>
  </section>

  // ----- The case itself. -----
  const snap = ledger.snapshot
  const p = ledger.preview
  const policyOf = (id: string): Policy | undefined => snap.policies[id] ?? ledger.policy_choices.find(c => c.id === id)
  const factById = (id: string) => snap.facts.find(f => f.id === id)
  const nameOf = (id: string) => factById(id)?.label ?? id
  const audited = snap.facts.filter(f => ['financial_statements', 'notes'].includes(f.source_kind))
  const disclosed = snap.facts.filter(f => f.source_kind === 'company_shariah_disclosure')
  const treatmentOf = (id: string) => snap.treatments.find(t => t.fact_id === id)
  const breakdownOf = (id: string) => snap.breakdowns?.find(b => b.total_fact_id === id)
  const treatmentSettled = (f: LFact) => {
    if (breakdownOf(f.id)) return true
    const t = treatmentOf(f.id)
    return !!t?.allocations && ['accepted', 'corrected'].includes(t.review.status)
  }
  const cardState = (f: LFact): CardState => f.review.status === 'rejected' ? 'unused'
    : f.review.status === 'unreviewed' || (!treatmentSettled(f) && (f.reviewed.component !== null || !!treatmentOf(f.id)?.proposal)) ? 'todo' : 'done'
  const todo = [...p.blocking.map(i => ({ ...i, before: 'any' as const })), ...p.undecided.map(i => ({ ...i, before: 'pass' as const }))]
  const where = (i: Item): Tab => ['question', 'contradiction', 'applicability', 'check', 'benchmark'].includes(i.kind) ? 'questions' : 'figures'
  const figuresLeft = todo.filter(i => where(i) === 'figures').length
  const questionsLeft = todo.filter(i => where(i) === 'questions').length
  const saved = ledger.latest_calculation
  const showSaved = status === 'completed' && !!saved && !ledger.changed_since_latest
  const verdict = VERDICT[showSaved ? saved!.screening_result : p.screening_result]

  function openEditor(edit: Editing, f?: LFact) {
    setEditing(edit); setReason(''); setError('')
    if (f) {
      setValues({ ...f.reviewed })
      const t = treatmentOf(f.id)
      const current: Alloc[] = t?.allocations ?? (t?.proposal ? [{ policy_id: t.proposal.policy_id, share: '1' }] : [{ policy_id: 'SC-BI-PERMISSIBLE', share: '1' }])
      setParts(current.map(a => ({ policy_id: a.policy_id, percent: shiftDecimal(a.share, 2) })))
    }
  }
  function saveChange(f: LFact) {
    if (!editing) return
    const decisions: Decision[] = []
    const changed = Object.fromEntries(Object.entries(values).filter(([k, v]) => (f.reviewed as Record<string, unknown>)[k] !== v)) as Partial<Values>
    if (Object.keys(changed).length) decisions.push({ subject: `fact:${f.id}`, action: 'correct', rationale: reason, values: changed })
    if (!breakdownOf(f.id)) {
      if (parts.some(x => !/^\d+(\.\d+)?$/.test(x.percent.trim()))) { setError('Write each part as a number of percent, for example 40 or 12.5.'); return }
      const allocations = parts.map(x => ({ policy_id: x.policy_id, share: shiftDecimal(x.percent.trim(), -2) }))
      const t = treatmentOf(f.id)
      const before = t?.allocations ?? (t?.proposal ? [{ policy_id: t.proposal.policy_id, share: '1' }] : null)
      const same = !!before && before.length === allocations.length && before.every((a, i) => a.policy_id === allocations[i].policy_id && shiftDecimal(a.share, 0) === allocations[i].share)
      const settled = !!t?.allocations && ['accepted', 'corrected'].includes(t.review.status)
      if (!same || !settled) decisions.push({ subject: `treatment:${f.id}`, action: 'correct', rationale: reason, allocations })
    }
    if (!decisions.length) { setError('Nothing was changed. Change the amount or how it counts, or use Agree.'); return }
    // Saving a change means the reviewer checked the card: an amount left as it is is accepted with it.
    if (!Object.keys(changed).length && f.review.status === 'unreviewed') decisions.unshift({ subject: `fact:${f.id}`, action: 'accept' })
    if (reason.trim().length < 3) { setError('Say briefly why you changed it.'); return }
    void send(decisions, editing.key)
  }
  function saveReason() {
    if (!editing) return
    if (reason.trim().length < 3) { setError('Please write a short reason.'); return }
    void send([{ subject: editing.subject, action: editing.action, rationale: reason }], editing.key)
  }
  const reasonBox = (key: string) => editing?.key === key && editing.kind === 'reason' && <div className="case-editor">
    <label>{editing.label}<textarea autoFocus value={reason} onChange={e => setReason(e.target.value)} maxLength={2000} placeholder={editing.placeholder ?? 'For example, what you checked in the report'}/></label>
    <div className="case-actions"><button className="secondary small-button" onClick={() => setEditing(null)}>Cancel</button><button className="small-button" disabled={working} onClick={saveReason}>Save</button></div>
  </div>

  /** One audited figure: amount, what the AI says, and the reviewer's buttons. */
  function FigureCard(f: LFact) {
    const t: LTreatment | undefined = treatmentOf(f.id)
    const b = breakdownOf(f.id)
    const state = cardState(f)
    const tStatus = t?.review.status ?? 'unreviewed'
    const proposal = t?.proposal
    const counts = t?.allocations && ['accepted', 'corrected'].includes(tStatus) ? t.allocations : null
    const changedFields = f.review.status === 'corrected' ? Object.keys(f.review.values ?? {}) : []
    const key = `${f.id}:change`
    const shown: Alloc[] | null = counts ?? (proposal ? [{ policy_id: proposal.policy_id, share: '1' }] : null)
    const tone = b ? 'parts' : toneOf(shown?.map(a => policyOf(a.policy_id)))
    const scope = f.reviewed.scope !== 'group' ? (f.reviewed.scope === 'company' ? 'Company only, not the group' : 'Not clear if group or company') : null
    return <article key={f.id} className={`fig-card ${state}`} aria-label={f.label}>
      <header className="fig-head">
        <div className="fig-title"><h4>{f.label}</h4>
          <p className="fig-meta"><span>Page {f.value_page}</span><span>{f.reviewed.period}</span>{scope && <span>{scope}</span>}
            <button className="text-button" onClick={() => onOpenEvidence(f.value_evidence_id)}>Show in PDF</button></p></div>
        <span className={`fig-pill ${state}`}>{state === 'todo' ? 'To check' : state === 'unused' ? 'Not used' : f.review.status === 'corrected' || tStatus === 'corrected' ? 'Checked, you changed it' : 'Checked'}</span>
      </header>
      <div className="fig-body">
        <p className="fig-amount">{fullAmount(f.reviewed)}</p>
        {changedFields.includes('amount') && <p className="fig-was">The AI read {fullAmount(f.proposed)}</p>}
        <p className="fig-part">Part of total income: <b>{f.reviewed.component ? PART[f.reviewed.component] : 'No'}</b>{changedFields.includes('component') ? ` (the AI said ${f.proposed.component ? PART[f.proposed.component] : 'no'})` : ''}</p>
        <div className={`fig-verdict ${tone}`}>
          <span className="fig-verdict-label">{counts || b ? 'Counts as' : 'The AI says'}</span>
          <div className="fig-verdict-text">
            {b ? <span className="fig-count">Counted through its parts: {b.component_fact_ids.map(nameOf).join(', ')}.</span>
              : counts ? counts.map(a => <span key={a.policy_id} className="fig-count">{a.share !== '1' ? `${shareText(a.share)} of it: ` : ''}{countsText(policyOf(a.policy_id), a.policy_id)}</span>)
              : proposal ? <span className="fig-count">{countsText(policyOf(proposal.policy_id), proposal.policy_id)}</span>
              : <span className="fig-count">No suggestion. Use Change to say how it counts.</span>}
            {counts && proposal && tStatus === 'corrected' && <span className="fig-verdict-sub">The AI suggested: {countsText(policyOf(proposal.policy_id), proposal.policy_id)}.</span>}
          </div>
          {proposal?.evidence_ids?.[0] && <button className="text-button" onClick={() => onOpenEvidence(proposal.evidence_ids[0])}>See why</button>}
        </div>
        {proposal && !counts && proposal.status === 'needs_review' && <p className="fig-note">The AI is not sure. {proposal.review_reason}</p>}
        {proposal && proposal.changed_by === 'second_check' && proposal.original_policy_id && <p className="fig-note">A second AI check changed this from “{policyOf(proposal.original_policy_id)?.title ?? proposal.original_policy_id}”.</p>}
        {tStatus === 'outdated' && <p className="fig-note">The AI changed its suggestion after you agreed. Please check it again.</p>}
        {(f.review.rationale || t?.review.rationale) && <p className="fig-yours"><b>Your reason:</b> {[f.review.rationale, t?.review.rationale].filter(Boolean).filter((x, i, a) => a.indexOf(x) === i).join(' ')}</p>}
      </div>
      {canEdit && <footer className="fig-foot">
        {state === 'todo' && <button className="secondary small-button" disabled={working || (!proposal && !b && f.review.status !== 'unreviewed')} onClick={() => void send([
          ...(f.review.status === 'unreviewed' ? [{ subject: `fact:${f.id}`, action: 'accept' }] : []),
          ...(proposal && !counts ? [{ subject: `treatment:${f.id}`, action: 'accept' }] : [])])}>Agree</button>}
        <button className="secondary small-button" onClick={() => openEditor({ key, kind: 'change', subject: `fact:${f.id}`, action: 'correct', label: 'Why you changed it' }, f)}>Change</button>
        {state !== 'unused' && <button className="secondary small-button" onClick={() => openEditor({ key: `${f.id}:reject`, kind: 'reason', subject: `fact:${f.id}`, action: 'reject', label: 'Why this figure should not be used' })}>Not used</button>}
        {(f.review.status !== 'unreviewed' || (t && tStatus !== 'unreviewed')) && <button className="text-button fig-undo" disabled={working} onClick={() => void send([
          ...(f.review.status !== 'unreviewed' ? [{ subject: `fact:${f.id}`, action: 'reopen' }] : []),
          ...(t && tStatus !== 'unreviewed' ? [{ subject: `treatment:${f.id}`, action: 'reopen' }] : [])])}>Undo my answer</button>}
      </footer>}
      {reasonBox(`${f.id}:reject`)}
      {editing?.key === key && <div className="case-editor">
        <div className="case-fields">
          <label>Amount as printed<input value={values.amount ?? ''} onChange={e => setValues(v => ({ ...v, amount: e.target.value }))}/></label>
          <label>Printed in<select value={values.unit} onChange={e => setValues(v => ({ ...v, unit: e.target.value }))}>{Object.entries(UNIT).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label>Part of total income<select value={values.component ?? ''} onChange={e => setValues(v => ({ ...v, component: e.target.value || null }))}><option value="">No</option>{Object.entries(PART).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        </div>
        <details className="case-more"><summary>Year, currency and group or company</summary><div className="case-fields">
          <label>Year<input value={values.period ?? ''} onChange={e => setValues(v => ({ ...v, period: e.target.value }))}/></label>
          <label>Currency<input value={values.currency ?? ''} maxLength={3} onChange={e => setValues(v => ({ ...v, currency: e.target.value.toUpperCase() }))}/></label>
          <label>Whose figure<select value={values.scope} onChange={e => setValues(v => ({ ...v, scope: e.target.value }))}><option value="group">The group</option><option value="company">The company only</option><option value="unknown">Not clear</option></select></label>
        </div></details>
        {!b && <fieldset className="case-parts"><legend>How it counts</legend>
          <p className="hint">If only part of the figure is not allowed, split it. The parts must add up to 100%.</p>
          {parts.map((x, i) => <div key={i} className="case-part">
            <select aria-label="Type of income" value={x.policy_id} onChange={e => setParts(list => list.map((y, j) => j === i ? { ...y, policy_id: e.target.value } : y))}>
              {ledger!.policy_choices.map(c => <option key={c.id} value={c.id}>{countsText(c, c.id)}{c.requires_review ? ' (you confirm it applies)' : ''}</option>)}</select>
            <label className="case-percent"><input aria-label="Percent of the figure" inputMode="decimal" value={x.percent} onChange={e => setParts(list => list.map((y, j) => j === i ? { ...y, percent: e.target.value } : y))}/>%</label>
            {parts.length > 1 && <button className="text-button" onClick={() => setParts(list => list.filter((_, j) => j !== i))}>Remove</button>}
          </div>)}
          <p className="hint">Adds up to {grouped(String(Number(parts.reduce((s, x) => s + (Number(x.percent) || 0), 0).toFixed(6))))}%. <button className="text-button" onClick={() => setParts(list => [...list, { policy_id: 'SC-BI-PERMISSIBLE', percent: String(Math.max(0, Number((100 - list.reduce((s, x) => s + (Number(x.percent) || 0), 0)).toFixed(6)))) }])}>Add a part</button></p>
        </fieldset>}
        <label>{editing.label}<textarea value={reason} onChange={e => setReason(e.target.value)} maxLength={2000} placeholder="For example: 40% of rent is from cinema tenants, per the lease note on page 120"/></label>
        <div className="case-actions"><button className="secondary small-button" onClick={() => setEditing(null)}>Cancel</button><button className="small-button" disabled={working} onClick={() => saveChange(f)}>Save change</button></div>
      </div>}
    </article>
  }

  /** A to-do line in plain words, with the place to deal with it. */
  function todoTitle(i: Item): string {
    const fact = i.fact_id ?? i.id
    switch (i.kind) {
      case 'fact': return `Check the figure “${nameOf(i.id)}”`
      case 'treatment': return `Say how “${nameOf(i.id)}” counts`
      case 'applicability': return `Confirm a rule applies: ${policyOf(i.id)?.title ?? i.id}`
      case 'question': return `Answer: ${snap.questions.find(q => q.id === i.id)?.text ?? 'a question from the AI'}`
      case 'contradiction': return `Sort out: ${snap.contradictions.find(x => x.id === i.id)?.text ?? 'two figures that disagree'}`
      case 'check': return CHECK[i.id] ?? 'Confirm a check'
      case 'component': return `Total income has no ${(PART[i.id] ?? i.id).toLowerCase()}`
      case 'benchmark': return 'The 5% limit does not apply to this year'
      default: return factById(fact) ? `Fix a problem with “${nameOf(fact)}”` : 'Fix a problem with the figures'
    }
  }

  const openQuestions = [...snap.questions.map(q => ({ ...q, kind: 'question' as const })), ...snap.contradictions.map(x => ({ ...x, kind: 'contradiction' as const }))]
  const checks = todo.filter(i => i.kind === 'check')
  const rules = Object.entries(snap.applicability)
  const numeratorByFact = p.numerator_items.reduce<Record<string, Result['numerator_items']>>((acc, i) => ({ ...acc, [i.fact_id]: [...(acc[i.fact_id] ?? []), i] }), {})
  const incomeParts = Object.entries(p.denominator_components)
  const totalKnown = incomeParts.every(([, x]) => x.status !== 'missing')
  const pendingAmount = (ids: string[]) => ringgit(addDecimals(ids.map(id => { const f = factById(id); return f ? shiftDecimal(f.reviewed.amount, SHIFT[f.reviewed.unit] ?? 0) : '0' })), factById(ids[0])?.reviewed.currency)
  const quoted = (ids: string[]) => ids.map(id => `“${nameOf(id)}”`).join(' and ')
  /** One part of total income, as a line of the sum. On the figures tab it also carries the reviewer's buttons. */
  function partRow(c: string, x: Result['denominator_components'][string], onFigures: boolean): SumRow {
    const amount = x.status === 'mapped' ? ringgit(x.amount, p.currency) : x.status === 'confirmed_absent' ? ringgit('0', p.currency)
      : x.waiting_for ? <><span className="sum-pending">{pendingAmount(x.waiting_for)}</span><Tag tone="warn">Not checked yet</Tag></>
      : <Tag tone="bad">No figure found</Tag>
    const source = x.status === 'mapped' ? `From ${x.fact_ids.map(nameOf).join(' + ')}`
      : x.status === 'confirmed_absent' ? `None in the report. ${x.rationale ?? ''}`
      : x.waiting_for ? (onFigures ? `Check ${quoted(x.waiting_for)} above to count it.` : `Counts once you check ${quoted(x.waiting_for)}.`)
      : 'No line in the report was picked for this part. If the report has none, confirm that.'
    const action = !onFigures || !canEdit ? undefined
      : x.status === 'missing' && !x.waiting_for ? <button className="secondary small-button" onClick={() => openEditor({ key: `part:${c}`, kind: 'reason', subject: `component:${c}`, action: 'confirm_absent', label: `How you know the report has no ${PART[c].toLowerCase()}`, placeholder: 'For example: the income statement on page 74 has no such line' })}>Confirm there is none</button>
      : x.status === 'confirmed_absent' ? <button className="text-button" disabled={working} onClick={() => void send([{ subject: `component:${c}`, action: 'reopen' }])}>Undo</button> : undefined
    return { key: c, name: PART[c], source, amount, action, edit: onFigures ? reasonBox(`part:${c}`) || undefined : undefined, state: x.status === 'missing' ? 'open' : undefined }
  }
  const incomeTotal = {
    name: 'Total income',
    amount: totalKnown ? ringgit(p.denominator, p.currency) : <Tag tone="warn">Not known yet</Tag>,
    note: totalKnown ? undefined : `Every part needs a figure, or your confirmation that there is none.${shiftDecimal(p.denominator, 0) !== '0' ? ` Checked so far: ${ringgit(p.denominator, p.currency)}.` : ''}`,
  }

  /** One plain sentence: why the result is what it is. */
  function summary(r: Result | null) {
    if (!r) return ''
    const share = r.ratio_percent ?? r.settled_ratio_percent
    if (r.screening_result === 'passes_business_income_screen') return `${percent(share)} of the company’s income comes from activities that are not allowed. That is under the 5% limit.`
    if (r.screening_result === 'fails_business_income_screen') return r.ratio_percent != null
      ? `${percent(share)} of the company’s income comes from activities that are not allowed. The limit is under 5%.`
      : `At least ${percent(share)} of the company’s income comes from activities that are not allowed, even before the unchecked items. The limit is under 5%.`
    return `Some things were not checked, so the test cannot say pass or fail.`
  }

  return <section className="view case">
    {error && <p className="error" role="alert">{error}</p>}

    {/* The answer, always at the top. */}
    {status === 'ready_for_review'
      ? <Banner tone="check" word="Your check is needed" lead={todo.length ? `${todo.length} thing${todo.length === 1 ? '' : 's'} left to check.` : 'Everything is checked. You can finish now.'}>
          <Gauge result={p} label={`If you finish now: ${VERDICT[p.screening_result].word}`}/>
          <div className="case-actions">
            <button disabled={working} onClick={() => void decide('accept')}>Finish and save result</button>
            <button className="secondary" disabled={working} onClick={() => setAskAgain(v => !v)} aria-expanded={askAgain}>Ask the AI to look again</button>
          </div>
          {todo.length > 0 && <p className="hint">You can finish before everything is checked, but the result will then say there is not enough information (or fail, if the checked figures alone already go over 5%).</p>}
          {askAgain && <AskAgain busy={working} note={note} setNote={setNote} onSend={() => void decide('investigate')}/>}
        </Banner>
      : <Banner tone={verdict.tone} word={verdict.word} lead={!showSaved ? (saved ? 'You changed some answers after this result was saved. Save again to include them.' : 'Finished, but no result was saved yet. Save it to keep it.') : summary(saved!.screening_result === p.screening_result ? p : null)}>
          <Gauge result={p} label={showSaved ? 'Business income test' : `With your current answers: ${VERDICT[p.screening_result].word}`}/>
          {showSaved && <p className="hint">Saved {new Date(saved!.created_at).toLocaleString()}.</p>}
          <div className="case-actions">
            {!showSaved && <button disabled={working || !canEdit} onClick={() => void saveResult()}>{saved ? 'Save new result' : 'Save result'}</button>}
            {saved && <a className="button-link secondary" href={dossierUrl(assessment.id, saved.version, 'html')} target="_blank" rel="noreferrer">Open full report{!showSaved ? ' (saved result)' : ''}</a>}
          </div>
        </Banner>}

    <div className="case-tabs" role="tablist" aria-label="Report sections">
      {([['result', 'Result', null], ['figures', 'Check figures', figuresLeft], ['questions', 'Questions', questionsLeft], ['find', 'Find in report', null]] as [Tab, string, number | null][])
        .map(([key, title, count]) => <button key={key} role="tab" id={`tab-${key}`} aria-selected={tab === key} aria-controls={`panel-${key}`} className={tab === key ? 'active' : ''} onClick={() => setTab(key)}>
          {title}{count ? <span className="case-count" aria-label={`${count} to do`}>{count}</span> : null}</button>)}
    </div>

    {tab === 'result' && <div role="tabpanel" id="panel-result" aria-labelledby="tab-result" className="case-panel">
      <section className="panel"><h3>How the result is worked out</h3>
      <div className="case-sum">
        <div><span>Non-allowed income</span><strong>{ringgit(p.numerator, p.currency)}</strong></div>
        <span className="case-op" aria-hidden="true">÷</span>
        <div><span>Total income</span><strong>{totalKnown ? ringgit(p.denominator, p.currency) : 'Not known yet'}</strong></div>
        <span className="case-op" aria-hidden="true">=</span>
        <div><span>Share</span><strong>{p.ratio_percent != null ? percent(p.ratio_percent) : p.settled_ratio_percent != null ? `${percent(p.settled_ratio_percent)} or more` : '—'}</strong></div>
      </div>
      <p className="hint">The company passes only if the share is under 5%. Exactly 5% fails. The numbers are worked out by the app from your answers, not by the AI.</p></section>

      <section className="panel"><h3>Non-allowed income</h3>
      <SumTable label="Non-allowed income" empty="None so far." rows={Object.entries(numeratorByFact).map(([id, items]) => ({ key: id, name: items[0].label,
        source: items.map(i => `${i.share !== '1' ? `${shareText(i.share)} of it, ` : ''}${i.policy_title}${i.factor !== '1' ? `, ${shareText(i.factor)} counts` : ''}`).join('; '),
        amount: ringgit(addDecimals(items.map(i => i.assessed)), items[0].currency) }))}
        total={p.numerator_items.length > 1 ? { name: 'Non-allowed income', amount: ringgit(p.numerator, p.currency) } : undefined}/></section>

      <section className="panel"><h3>Total income</h3>
      <SumTable label="Total income" rows={incomeParts.map(([c, x]) => partRow(c, x, false))} total={incomeTotal}/></section>

      {(p.warnings.length > 0 || p.disclosure_comparison) && <section className="panel"><h3>Things to note</h3><ul className="case-notes">
        {p.disclosure_comparison && <li>{p.disclosure_comparison.direction === 'matches' ? 'The company’s own figure for non-allowed income matches the checked figures.'
          : p.disclosure_comparison.direction === 'company_declares_less' ? `The company says its non-allowed income is ${ringgit(p.disclosure_comparison.declared, p.currency)}. The checked figures show ${ringgit(p.disclosure_comparison.found, p.currency)}, which is more. The company may be reporting too little.`
          : `The company says its non-allowed income is ${ringgit(p.disclosure_comparison.declared, p.currency)}, more than the ${ringgit(p.disclosure_comparison.found, p.currency)} in the checked figures.`}</li>}
        {p.warnings.filter(w => !(p.disclosure_comparison && w.startsWith('The company declares'))).map(w => <li key={w}>{w}</li>)}
      </ul></section>}

      {todo.length > 0 && <section className="panel"><h3>Still to check ({todo.length})</h3><ul className="case-todo">{todo.map(i => <li key={`${i.kind}:${i.id}:${i.fact_id ?? ''}`}>
        <div><b>{todoTitle(i)}</b><span className="hint">{i.before === 'any' ? 'Needed before there can be any result.' : 'Needed before the company can pass.'}{['fact', 'treatment', 'question', 'contradiction'].includes(i.kind) ? '' : ` ${i.text}`}</span></div>
        <button className="secondary small-button" onClick={() => setTab(where(i))}>{where(i) === 'figures' ? 'Go to figures' : 'Go to questions'}</button></li>)}</ul></section>}

      <p className="case-scope">This checks business income only, using the Securities Commission’s 5% limit. It is not a full Shariah ruling on the company.</p>
    </div>}

    {tab === 'figures' && <div role="tabpanel" id="panel-figures" aria-labelledby="tab-figures" className="case-panel">
      <section className="panel"><h3>Figures to check</h3>
      <p className="case-intro">These are the income figures the AI found in the audited accounts. For each one, check the amount on the page, then agree, change it, or mark it not used. Nothing counts until you check it.</p>
      <div className="fig-grid">{audited.map(FigureCard)}</div></section>

      <section className="panel"><h3>Total income</h3>
      <p className="case-intro">Total income is revenue, plus other income, plus share of profit from associates and joint ventures. If the report has none of a part, confirm that.</p>
      <SumTable label="Total income" rows={incomeParts.map(([c, x]) => partRow(c, x, true))} total={incomeTotal}/></section>

      {disclosed.length > 0 && <section className="panel"><h3>The company’s own figures</h3>
        <p className="case-intro">Some companies publish their own Shariah figures. They are used only as a cross-check: they can make the test stricter, never easier. They are used as shown unless you mark them not used.</p>
        <div className="fig-grid">{disclosed.map(f => <article key={f.id} className={`fig-card compact ${f.review.status === 'rejected' ? 'unused' : f.review.status === 'unreviewed' ? 'neutral' : 'done'}`} aria-label={f.label}>
          <header className="fig-head">
            <div className="fig-title"><h4>{f.label}</h4>
              <p className="fig-meta"><span>Page {f.value_page}</span><span>{f.company_label === 'non_compliant' ? 'The company calls this non-allowed income' : f.company_label === 'total' ? 'The company’s total income' : f.company_label.replaceAll('_', ' ')}</span>
                <button className="text-button" onClick={() => onOpenEvidence(f.value_evidence_id)}>Show in PDF</button></p></div>
            <span className={`fig-pill ${f.review.status === 'rejected' ? 'unused' : f.review.status === 'unreviewed' ? 'neutral' : 'done'}`}>{f.review.status === 'rejected' ? 'Not used' : f.review.status === 'unreviewed' ? 'Used as shown' : 'You agreed'}</span>
          </header>
          <div className="fig-body"><p className="fig-amount">{fullAmount(f.reviewed)}</p>
            {f.review.rationale && <p className="fig-yours"><b>Your reason:</b> {f.review.rationale}</p>}</div>
          {canEdit && <footer className="fig-foot">{f.review.status === 'unreviewed' ? <><button className="secondary small-button" disabled={working} onClick={() => void send([{ subject: `fact:${f.id}`, action: 'accept' }])}>Agree</button>
              <button className="secondary small-button" onClick={() => openEditor({ key: `${f.id}:reject`, kind: 'reason', subject: `fact:${f.id}`, action: 'reject', label: 'Why this line should not be used' })}>Not used</button></>
              : <button className="text-button fig-undo" disabled={working} onClick={() => void send([{ subject: `fact:${f.id}`, action: 'reopen' }])}>Undo my answer</button>}</footer>}
          {reasonBox(`${f.id}:reject`)}
        </article>)}</div></section>}
    </div>}

    {tab === 'questions' && <div role="tabpanel" id="panel-questions" aria-labelledby="tab-questions" className="case-panel">
      {openQuestions.length + rules.length + checks.length + Object.keys(snap.acknowledgements).length + todo.filter(i => i.kind === 'benchmark').length === 0
        ? <p className="muted">No questions. The AI did not leave anything for you to answer.</p> : <section className="panel"><h3>Questions, rules and checks</h3>
        {todo.filter(i => i.kind === 'benchmark').map(i => <QA key={i.id} title="The 5% limit does not apply to this year" detail={i.text}/>)}
        {openQuestions.map(q => <QA key={q.id} done={q.status === 'closed'} title={q.kind === 'question' ? q.text : `Two figures disagree: ${q.text}`} detail={q.why ?? undefined}
          answer={q.status === 'closed' ? q.closed?.rationale : undefined}>
          {canEdit && (q.status === 'open'
            ? <button className="secondary small-button" onClick={() => openEditor({ key: `${q.kind}:${q.id}`, kind: 'reason', subject: `${q.kind}:${q.id}`, action: 'close', label: 'Your answer' })}>Answer</button>
            : <button className="text-button" disabled={working} onClick={() => void send([{ subject: `${q.kind}:${q.id}`, action: 'reopen' }])}>Change my answer</button>)}
          {reasonBox(`${q.kind}:${q.id}`)}</QA>)}
        {rules.map(([id, a]) => <QA key={id} done={a.status !== 'unconfirmed'} title={`Does this rule apply to this report? ${policyOf(id)?.title ?? id}`} detail={[policyOf(id)?.rule, policyOf(id)?.note].filter(Boolean).join(' ')}
          answer={a.status === 'applies' ? `Yes. ${a.rationale ?? ''}` : a.status === 'does_not_apply' ? `No. ${a.rationale ?? ''}` : undefined}>
          {canEdit && (a.status === 'unconfirmed' ? <>
            <button className="secondary small-button" onClick={() => openEditor({ key: `policy:${id}`, kind: 'reason', subject: `policy:${id}`, action: 'applies', label: 'Why it applies' })}>Yes, it applies</button>
            <button className="secondary small-button" onClick={() => openEditor({ key: `policy:${id}`, kind: 'reason', subject: `policy:${id}`, action: 'does_not_apply', label: 'Why it does not apply' })}>No</button></>
            : <button className="text-button" disabled={working} onClick={() => void send([{ subject: `policy:${id}`, action: 'reopen' }])}>Change my answer</button>)}
          {reasonBox(`policy:${id}`)}</QA>)}
        {checks.map(c => <QA key={c.id} title={CHECK[c.id] ?? c.id} detail={c.text}>
          {canEdit && <button className="secondary small-button" onClick={() => openEditor({ key: `check:${c.id}`, kind: 'reason', subject: `check:${c.id}`, action: 'acknowledge', label: 'Why this does not change the result' })}>Explain why it is fine</button>}
          {reasonBox(`check:${c.id}`)}</QA>)}
        {Object.entries(snap.acknowledgements).map(([id, a]) => <QA key={`ack-${id}`} done title={CHECK[id] ?? ledger.checks[id] ?? id} answer={a.rationale}>
          {canEdit && <button className="text-button" disabled={working} onClick={() => void send([{ subject: `check:${id}`, action: 'reopen' }])}>Change my answer</button>}</QA>)}
      </section>}
    </div>}

    {tab === 'find' && <div role="tabpanel" id="panel-find" aria-labelledby="tab-find" className="case-panel"><section className="panel"><FindInReport embedded assessmentId={assessment.id} selectedId={selectedId} onSelect={onSelectEvidence}/></section></div>}
  </section>
}

function Banner({ tone, word, lead, children }: { tone: string; word: string; lead: string; children?: ReactNode }) {
  return <section className={`verdict ${tone}`} aria-label="Result">
    <h2 className="verdict-word">{word}</h2>
    <p className="verdict-lead">{lead}</p>
    {children}
  </section>
}

/** The share of non-allowed income against the 5% limit, drawn on a 0–10% scale. */
function Gauge({ result, label }: { result: Result; label: string }) {
  const exact = result.ratio_percent
  const low = exact ?? result.settled_ratio_percent
  const high = exact ?? result.ratio_percent_if_undecided_non_compliant
  const at = (v: string | null) => v == null ? null : Math.min(100, Math.max(0, Number(v) * 10))
  const a = at(low), b = at(high)
  return <div className="gauge">
    <p className="gauge-label"><span>{label}</span>
      <strong>{exact != null ? percent(exact) : low != null ? `${percent(low)} to ${percent(high)}` : 'No share yet'}</strong>
      <span className="hint">The limit is under 5%.</span></p>
    <div className="gauge-track" role="img" aria-label={exact != null ? `${percent(exact)} against a 5% limit` : low != null ? `Between ${percent(low)} and ${percent(high)}, against a 5% limit` : 'No share yet'}>
      {a != null && <div className="gauge-fill" style={{ width: `${a}%` }}/>}
      {a != null && b != null && b > a && <div className="gauge-range" style={{ left: `${a}%`, width: `${b - a}%` }}/>}
      <div className="gauge-limit"/>
    </div>
    <div className="gauge-scale" aria-hidden="true"><span>0%</span><span>5% limit</span><span>10% or more</span></div>
  </div>
}

function AskAgain({ busy, note, setNote, onSend, onFinish, open }: { busy: boolean; note: string; setNote: (v: string) => void; onSend: () => void; onFinish?: () => void; open?: boolean }) {
  return <div className="case-editor">
    <label>What should the AI look at again?{open ? '' : ' (optional)'}<textarea value={note} onChange={e => setNote(e.target.value)} maxLength={4000} placeholder="For example: other income on page 94 is not explained; look for its breakdown in the notes"/></label>
    <p className="hint">The AI reads the report again with your note. Your answers so far are kept; if the AI changes a figure, it will ask you again.</p>
    <div className="case-actions"><button className="small-button" disabled={busy} onClick={onSend}>Send to the AI</button>{onFinish && <button className="secondary small-button" disabled={busy} onClick={onFinish}>Finish without a result</button>}</div>
  </div>
}

function QA({ title, detail, answer, done, children }: { title: string; detail?: string; answer?: string; done?: boolean; children?: ReactNode }) {
  return <article className={`fig-card qa ${done ? 'done' : 'todo'}`}>
    <header className="fig-head"><div className="fig-title"><h4>{title}</h4></div>
      <span className={`fig-pill ${done ? 'done' : 'todo'}`}>{done ? 'Answered' : 'To answer'}</span></header>
    {(detail || answer) && <div className="fig-body">
      {detail && <p className="qa-detail">{detail}</p>}
      {answer && <p className="fig-yours"><b>Your answer:</b> {answer}</p>}</div>}
    {children && <div className="fig-foot">{children}</div>}
  </article>
}

/** Search the report text. Results show the page and the text; the same line found twice is shown once. */
function FindInReport({ assessmentId, selectedId, onSelect, embedded }: { assessmentId: string; selectedId?: string; onSelect: (e: Evidence) => void; embedded?: boolean }) {
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<Evidence[]>([])
  const [error, setError] = useState('')
  useEffect(() => {
    if (!query.trim()) { setItems([]); return }
    let disposed = false
    const timer = window.setTimeout(() => { void request<Evidence[]>(`/assessments/${assessmentId}/evidence/search?q=${encodeURIComponent(query)}`).then(rows => { if (!disposed) { setItems(rows); setError('') } }).catch(e => { if (!disposed) setError((e as Error).message) }) }, 200)
    return () => { disposed = true; window.clearTimeout(timer) }
  }, [assessmentId, query])
  const seen = new Set<string>()
  const unique = items.filter(e => { const key = `${e.page}|${e.text.trim().toLowerCase()}`; if (seen.has(key)) return false; seen.add(key); return true })
  return <div className={embedded ? '' : 'case-find'}>
    {!embedded && <h3>Find in the report</h3>}
    <label>Search the report<input placeholder="For example: other income, Note 28, 6,430" value={query} onChange={e => setQuery(e.target.value)}/></label>
    {error && <p className="error">{error}</p>}
    {query.trim() && (unique.length === 0 ? <p className="muted">Nothing found.</p> : <ul className="find-results">{unique.map(e => <li key={e.id}>
      <button className={e.id === selectedId ? 'selected' : ''} onClick={() => onSelect(e)}><span className="find-page">Page {e.page}</span><span>{readable(e).table && <span className="find-kind">Table: </span>}{readable(e).text}</span></button></li>)}</ul>)}
    {!query.trim() && <p className="hint">Type a word or a number. Pick a result to see it highlighted in the PDF.</p>}
  </div>
}
