import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { request } from './api'

type Values = { amount: string; unit: string; currency: string; period: string; scope: string; component: string | null }
type Review = { status: string; rationale?: string; revision?: number; values?: Partial<Values>; classification_id?: string }
type LFact = { id: string; label: string; source_kind: string; company_label: string; role: string; value_evidence_id: string; value_page: number
  proposed: Values; review: Review; reviewed: Values }
type Alloc = { policy_id: string; share: string }
type LTreatment = { fact_id: string; review: Review; allocations: Alloc[] | null
  proposal: { classification_id: string; policy_id: string; status: string; review_reason: string | null; rationale: string | null; evidence_ids: string[]; changed_by: string | null; original_policy_id: string | null } | null }
type Open = { id: string; text: string; why?: string | null; fact_ids: string[]; components: string[]; status: 'open' | 'closed'; closed?: { rationale: string } }
type Policy = { id: string; title: string; factor: string; requires_review: boolean; note?: string; rule?: string }
type Item = { kind: string; id: string; text: string; amount?: string; fact_id?: string }
export type Result = {
  screening_result: 'passes_business_income_screen' | 'fails_business_income_screen' | 'insufficient_evidence'
  ratio_percent: string | null; settled_ratio_percent: string | null; ratio_percent_if_undecided_non_compliant: string | null
  numerator: string; denominator: string; currency: string | null; below_benchmark: boolean | null
  numerator_items: { fact_id: string; label: string; policy_id: string; policy_title: string; share: string; factor: string; assessed: string }[]
  denominator_components: Record<string, { status: 'mapped' | 'confirmed_absent' | 'missing'; fact_ids: string[]; amount: string | null; rationale?: string; waiting_for?: string[] }>
  blocking: Item[]; undecided: Item[]; warnings: string[]; explanation: string[]; scope_note: string
  coverage: { complete: boolean; status: string; unreviewed_elements: number; pages_not_fully_read: number[] }
}
type Calc = { version: number; trigger: string; ledger_revision: number; screening_result: Result['screening_result']; ratio_percent: string | null; result_sha256: string; created_at: string }
type History = { id: number; subject: string; action: string; rationale: string; review_round: number; created_at: string }
type Ledger = {
  available: boolean; revision: number; editable: boolean; status: string; preview: Result; history: History[]; calculations: Calc[]
  latest_calculation: Calc | null; changed_since_latest: boolean; policy_choices: Policy[]; checks: Record<string, string>
  snapshot: { facts: LFact[]; treatments: LTreatment[]; policies: Record<string, Policy>; applicability: Record<string, { status: string; rationale?: string }>
    questions: Open[]; contradictions: Open[]; acknowledgements: Record<string, { rationale: string }>; components_absent: Record<string, { rationale: string }> }
}
type Decision = { subject: string; action: string; rationale?: string; values?: Partial<Values>; allocations?: Alloc[] }

const OUTCOME: Record<string, string> = {
  passes_business_income_screen: 'Passes the business-income screen', fails_business_income_screen: 'Fails the business-income screen', insufficient_evidence: 'Insufficient evidence',
}
const COMPONENT: Record<string, string> = { revenue: 'Revenue', other_income: 'Other income', share_of_profit: 'Share of profit' }
const UNIT: Record<string, string> = { units: 'RM', thousands: "RM'000", millions: 'RM million', billions: 'RM billion' }
const STATE: Record<string, string> = { unreviewed: 'Not decided', accepted: 'Accepted', corrected: 'Corrected', rejected: 'Rejected', outdated: 'Proposal changed' }
const num = (v: string | null | undefined) => v == null ? '—' : Number(v).toLocaleString('en-MY', { maximumFractionDigits: 2 })
const pct = (v: string | null | undefined) => v == null ? '—' : `${Number(v).toLocaleString('en-MY', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}%`
const money = (v: string | null | undefined, currency?: string | null) => v == null ? '—' : `${currency === 'MYR' || !currency ? 'RM' : currency} ${num(v)}`

export const outcomeText = (r: string) => OUTCOME[r] ?? r.replaceAll('_', ' ')

/** The result block: what the reviewed figures give, with the reasons a result is not yet possible. */
export function ResultCard({ result, title }: { result: Result; title: string }) {
  const r = result
  return <div className={`ledger-result ${r.screening_result}`}>
    <div className="ledger-result-head"><span className="hint">{title}</span><strong>{outcomeText(r.screening_result)}</strong>
      {(r.ratio_percent ?? r.settled_ratio_percent) != null && <span className="ledger-ratio">{r.ratio_percent != null ? pct(r.ratio_percent) : `${pct(r.settled_ratio_percent)} – ${pct(r.ratio_percent_if_undecided_non_compliant)}`}</span>}</div>
    {r.explanation.map(line => <p key={line}>{line}</p>)}
    <p className="hint">{r.scope_note} The 5% limit is strict and compared before rounding.</p>
  </div>
}

/** Short form for the Overview: what accepting now would freeze, and the ledger revision being accepted. */
export function LedgerBrief({ assessmentId, status, onOpen, onRevision }: { assessmentId: string; status: string; onOpen: () => void; onRevision: (revision: number | null) => void }) {
  const [ledger, setLedger] = useState<Ledger | null>(null)
  useEffect(() => {
    let disposed = false
    void request<Ledger>(`/assessments/${assessmentId}/ledger`).then(l => { if (!disposed) { setLedger(l); onRevision(l.available ? l.revision : null) } }).catch(() => onRevision(null))
    return () => { disposed = true }
  }, [assessmentId, status])  // eslint-disable-line react-hooks/exhaustive-deps
  if (!ledger?.available) return null
  const p = ledger.preview
  return <div className="ledger-brief">
    <p><b>If you accept now: {outcomeText(p.screening_result)}</b>{p.ratio_percent != null ? ` (${pct(p.ratio_percent)})` : p.settled_ratio_percent != null ? ` (settled items give ${pct(p.settled_ratio_percent)})` : ''}.
      {p.blocking.length + p.undecided.length > 0 && <> {p.blocking.length + p.undecided.length} item(s) still need your decision.</>}</p>
    <button className="text-button" onClick={onOpen}>Open Review &amp; result</button>
  </div>
}

function Editor({ children, onCancel, onSave, busy, saveLabel = 'Save decision' }: { children: ReactNode; onCancel: () => void; onSave: () => void; busy: boolean; saveLabel?: string }) {
  return <div className="ledger-editor">{children}<div className="ledger-editor-actions"><button className="secondary small-button" onClick={onCancel}>Cancel</button><button className="small-button" disabled={busy} onClick={onSave}>{saveLabel}</button></div></div>
}

type Editing = { key: string; mode: 'fact' | 'treatment' | 'reject' | 'reason'; subject: string; action: string; label: string }

export function LedgerView({ assessmentId, status, onOpenEvidence }: { assessmentId: string; status: string; onOpenEvidence: (id: string) => void }) {
  const [ledger, setLedger] = useState<Ledger | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [rationale, setRationale] = useState('')
  const [values, setValues] = useState<Partial<Values>>({})
  const [allocations, setAllocations] = useState<Alloc[]>([])
  const [replays, setReplays] = useState<Record<number, { matches: boolean; differences: string[] }>>({})

  useEffect(() => {
    let disposed = false
    void request<Ledger>(`/assessments/${assessmentId}/ledger`).then(l => { if (!disposed) { setLedger(l); setError('') } }).catch(e => { if (!disposed) setError((e as Error).message) })
    return () => { disposed = true }
  }, [assessmentId, status])

  if (error && !ledger) return <section className="view"><h2>Review &amp; result</h2><p className="error">{error}</p></section>
  if (!ledger) return <section className="view"><h2>Review &amp; result</h2><p className="muted">Loading…</p></section>
  if (!ledger.available || !ledger.snapshot.facts.length) return <section className="view"><h2>Review &amp; result</h2><p className="muted">Nothing to review yet. Figures appear here after Haiku has investigated the report.</p></section>

  const snap = ledger.snapshot
  const p = ledger.preview
  const canEdit = ledger.editable && status !== 'running'
  const facts = snap.facts.filter(f => ['financial_statements', 'notes'].includes(f.source_kind))
  const disclosed = snap.facts.filter(f => f.source_kind === 'company_shariah_disclosure')
  const treatment = (id: string) => snap.treatments.find(t => t.fact_id === id)
  const policyTitle = (id: string) => snap.policies[id]?.title ?? ledger.policy_choices.find(c => c.id === id)?.title ?? id
  const assessed = (id: string) => p.numerator_items.filter(i => i.fact_id === id).reduce((sum, i) => sum + Number(i.assessed), 0)
  const needs = [...p.blocking.map(i => ({ ...i, level: 'any' })), ...p.undecided.map(i => ({ ...i, level: 'pass' }))]
  const checkItems = needs.filter(i => i.kind === 'check')
  const pendingPolicies = Object.entries(snap.applicability)

  /** Record decisions. A save closes only the editor it came from, so a save finishing late never closes an editor opened meanwhile. */
  async function send(decisions: Decision[], editorKey?: string) {
    setBusy(true); setError('')
    try {
      const next = await request<Ledger>(`/assessments/${assessmentId}/ledger`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ based_on_revision: ledger!.revision, decisions }) })
      setLedger(next)
      if (editorKey) setEditing(current => current?.key === editorKey ? null : current)
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  function open(edit: Editing, fact?: LFact, t?: LTreatment) {
    setEditing(edit); setRationale(''); setError('')
    if (fact) setValues({ ...fact.reviewed })
    if (edit.mode === 'treatment') setAllocations(t?.allocations?.map(a => ({ ...a })) ?? (t?.proposal ? [{ policy_id: t.proposal.policy_id, share: '1' }] : [{ policy_id: 'SC-BI-PERMISSIBLE', share: '1' }]))
  }
  function save() {
    if (!editing) return
    const base = { subject: editing.subject, action: editing.action, rationale }
    if (editing.mode === 'fact') {
      const f = snap.facts.find(x => `fact:${x.id}` === editing.subject)!
      const changed = Object.fromEntries(Object.entries(values).filter(([k, v]) => (f.reviewed as Record<string, unknown>)[k] !== v)) as Partial<Values>
      if (!Object.keys(changed).length) { setError('Nothing was changed. Edit a value, or use Accept.'); return }
      void send([{ ...base, values: changed }], editing.key)
    } else if (editing.mode === 'treatment') void send([{ ...base, allocations }], editing.key)
    else void send([base], editing.key)
  }
  async function recalculate() {
    setBusy(true); setError('')
    try {
      await request(`/assessments/${assessmentId}/calculate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ based_on_revision: ledger!.revision }) })
      setLedger(await request<Ledger>(`/assessments/${assessmentId}/ledger`))
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  async function replay(version: number) {
    try { const r = await request<{ matches: boolean; differences: string[] }>(`/assessments/${assessmentId}/calculations/${version}/replay`, { method: 'POST' }); setReplays(x => ({ ...x, [version]: r })) }
    catch (e) { setError((e as Error).message) }
  }

  const reasonEditor = (key: string) => editing?.key === key && <Editor busy={busy} onCancel={() => setEditing(null)} onSave={save}>
    <label>{editing.label}<textarea value={rationale} onChange={e => setRationale(e.target.value)} maxLength={2000} placeholder="Your reason, e.g. what you checked in the report"/></label>
  </Editor>
  const shareTotal = allocations.reduce((sum, a) => sum + (Number(a.share) || 0), 0)

  const factRow = (f: LFact) => {
    const t = treatment(f.id)
    const corrected = f.review.status === 'corrected' ? Object.keys(f.review.values ?? {}) : []
    const inTotal = f.reviewed.component
    const tStatus = t?.review.status ?? 'unreviewed'
    const rowEdit = editing?.key.startsWith(`${f.id}:`)
    return [<tr key={f.id} className={`ledger-row ${f.review.status}`}>
      <td><b>{f.label}</b><br/><span className="hint">{f.id} · page {f.value_page} · {f.reviewed.period}, {f.reviewed.scope}</span><br/><button className="text-button small" onClick={() => onOpenEvidence(f.value_evidence_id)}>Show in PDF</button></td>
      <td className="num">{num(f.reviewed.amount)}<br/><span className="hint">{UNIT[f.reviewed.unit] ?? f.reviewed.unit}{f.reviewed.currency !== 'MYR' ? ` ${f.reviewed.currency}` : ''}</span>
        {corrected.includes('amount') && <><br/><span className="hint">was {num(f.proposed.amount)}</span></>}</td>
      <td>{inTotal ? COMPONENT[inTotal] : <span className="muted">Not in total</span>}{corrected.includes('component') && <><br/><span className="hint">was {f.proposed.component ? COMPONENT[f.proposed.component] : 'not in total'}</span></>}</td>
      <td>{t?.allocations ? t.allocations.map(a => <span key={a.policy_id} className={`inv-use ${Number(snap.policies[a.policy_id]?.factor ?? 0) === 0 ? 'inv-use-ok' : 'inv-use-bad'}`}>{policyTitle(a.policy_id)}{a.share !== '1' ? ` × ${a.share} of the figure` : ''}</span>)
        : t?.proposal ? <span className="hint">Proposed: {policyTitle(t.proposal.policy_id)}{t.proposal.status === 'needs_review' ? ' (needs your decision)' : ''}{t.proposal.changed_by === 'second_check' && t.proposal.original_policy_id ? `, changed by the second check from ${policyTitle(t.proposal.original_policy_id)}` : ''}</span>
        : <span className="muted">No proposal</span>}
        {t?.proposal?.review_reason && !t.allocations && <><br/><span className="hint">{t.proposal.review_reason}</span></>}
        {t?.proposal?.evidence_ids?.[0] && <><br/><button className="text-button small" onClick={() => onOpenEvidence(t.proposal!.evidence_ids[0])}>Why</button></>}</td>
      <td className="num">{assessed(f.id) ? money(String(assessed(f.id)), f.reviewed.currency) : '—'}</td>
      <td><span className={`ledger-state ${f.review.status}`}>Figure: {STATE[f.review.status]}</span><span className={`ledger-state ${tStatus}`}>Treatment: {STATE[tStatus] ?? tStatus}</span>
        {(f.review.rationale || t?.review.rationale) && <span className="hint">{[f.review.rationale, t?.review.rationale].filter(Boolean).join(' · ')}</span>}</td>
      <td>{canEdit && <div className="ledger-actions">
        {(f.review.status === 'unreviewed' || (t?.proposal && tStatus === 'unreviewed')) && <button className="small-button" disabled={busy} onClick={() => void send([
          ...(f.review.status === 'unreviewed' ? [{ subject: `fact:${f.id}`, action: 'accept' }] : []),
          ...(t?.proposal && ['unreviewed', 'outdated'].includes(tStatus) ? [{ subject: `treatment:${f.id}`, action: 'accept' }] : [])])}>Accept as proposed</button>}
        <button className="secondary small-button" onClick={() => open({ key: `${f.id}:fact`, mode: 'fact', subject: `fact:${f.id}`, action: 'correct', label: 'Why the figure is corrected' }, f)}>Correct figure</button>
        <button className="secondary small-button" onClick={() => open({ key: `${f.id}:treatment`, mode: 'treatment', subject: `treatment:${f.id}`, action: 'correct', label: 'Why this treatment' }, f, t)}>Set treatment</button>
        {f.review.status !== 'rejected' && <button className="secondary small-button" onClick={() => open({ key: `${f.id}:reject`, mode: 'reason', subject: `fact:${f.id}`, action: 'reject', label: 'Why this figure is not used' })}>Reject</button>}
        {f.review.status !== 'unreviewed' && <button className="text-button small" disabled={busy} onClick={() => void send([{ subject: `fact:${f.id}`, action: 'reopen' }])}>Undo figure decision</button>}
        {t && tStatus !== 'unreviewed' && <button className="text-button small" disabled={busy} onClick={() => void send([{ subject: `treatment:${f.id}`, action: 'reopen' }])}>Undo treatment decision</button>}
      </div>}</td>
    </tr>,
    rowEdit && <tr key={`${f.id}-edit`} className="ledger-edit-row"><td colSpan={7}>
      {editing!.mode === 'reason' && reasonEditor(editing!.key)}
      {editing!.mode === 'fact' && <Editor busy={busy} onCancel={() => setEditing(null)} onSave={save}>
        <div className="ledger-fields">
          <label>Amount as printed<input value={values.amount ?? ''} onChange={e => setValues(v => ({ ...v, amount: e.target.value }))}/></label>
          <label>Unit<select value={values.unit} onChange={e => setValues(v => ({ ...v, unit: e.target.value }))}>{Object.entries(UNIT).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label>Currency<input value={values.currency ?? ''} maxLength={3} onChange={e => setValues(v => ({ ...v, currency: e.target.value.toUpperCase() }))}/></label>
          <label>Period<input value={values.period ?? ''} onChange={e => setValues(v => ({ ...v, period: e.target.value }))}/></label>
          <label>Scope<select value={values.scope} onChange={e => setValues(v => ({ ...v, scope: e.target.value }))}><option value="group">Group</option><option value="company">Company</option><option value="unknown">Unknown</option></select></label>
          <label>Group total income<select value={values.component ?? ''} onChange={e => setValues(v => ({ ...v, component: e.target.value || null }))}><option value="">Not part of it</option>{Object.entries(COMPONENT).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        </div>
        <label>{editing!.label}<textarea value={rationale} onChange={e => setRationale(e.target.value)} maxLength={2000}/></label>
      </Editor>}
      {editing!.mode === 'treatment' && <Editor busy={busy} onCancel={() => setEditing(null)} onSave={save}>
        <p className="hint">Split the figure into parts, one policy each. The shares must add up to exactly 1; use Permissible income for the permissible part.</p>
        {allocations.map((a, i) => <div key={i} className="ledger-alloc">
          <select value={a.policy_id} onChange={e => setAllocations(list => list.map((x, j) => j === i ? { ...x, policy_id: e.target.value } : x))}>
            {ledger.policy_choices.map(c => <option key={c.id} value={c.id}>{c.title} (factor {c.factor}){c.requires_review ? ', needs applicability' : ''}</option>)}</select>
          <input aria-label="Share of the figure" value={a.share} onChange={e => setAllocations(list => list.map((x, j) => j === i ? { ...x, share: e.target.value } : x))}/>
          {allocations.length > 1 && <button className="text-button small" onClick={() => setAllocations(list => list.filter((_, j) => j !== i))}>Remove</button>}
        </div>)}
        <p className="hint">Shares add up to {Number(shareTotal.toFixed(10))}. <button className="text-button small" onClick={() => setAllocations(list => [...list, { policy_id: 'SC-BI-PERMISSIBLE', share: String(Number((1 - shareTotal).toFixed(10))) }])}>Add a part</button></p>
        <label>{editing!.label}<textarea value={rationale} onChange={e => setRationale(e.target.value)} maxLength={2000} placeholder="e.g. 40% of rent is from cinema tenants, per the company's lease schedule"/></label>
      </Editor>}
    </td></tr>]
  }

  const decisionCount = needs.length
  return <section className="view ledger">
    <div className="panel-head"><h2>Review &amp; result</h2><span className="hint">Ledger revision {ledger.revision}</span></div>
    <p className="lead">Decide on each figure and its treatment. Every decision is kept with your reason; nothing Haiku proposed counts until you accept or correct it. The result is calculated from your decisions only, with exact decimals and no model.</p>
    {error && <p className="error" role="alert">{error}</p>}

    {ledger.latest_calculation && <section className="panel"><h3>Frozen result, version {ledger.latest_calculation.version}</h3>
      <p><b>{outcomeText(ledger.latest_calculation.screening_result)}</b>{ledger.latest_calculation.ratio_percent ? `: ${pct(ledger.latest_calculation.ratio_percent)}` : ''}. <span className="hint">Frozen {new Date(ledger.latest_calculation.created_at).toLocaleString()} from ledger revision {ledger.latest_calculation.ledger_revision}.</span></p>
      {ledger.changed_since_latest && <div className="extract-notice outdated"><strong>Your decisions have changed since this version.</strong><span>The frozen version stays as it was. Freeze a new version to include your changes.</span>
        {ledger.status === 'completed' && <button disabled={busy} onClick={() => void recalculate()}>Freeze a new version</button>}</div>}
      <DossierLinks assessmentId={assessmentId} version={ledger.latest_calculation.version}/>
    </section>}

    <section className="panel"><ResultCard result={p} title={ledger.status === 'completed' ? 'From your current decisions' : 'If you accept the review now'}/>
      {decisionCount > 0 && <><h3 className="sub-head">Still needed ({decisionCount})</h3><ul className="inv-open">
        {needs.map(i => <li key={`${i.kind}:${i.id}:${i.fact_id ?? ''}`} className={i.level === 'any' ? 'inv-conflict' : ''}><b>{i.text}</b><span className="hint">{i.level === 'any' ? 'Needed before any result.' : 'Needed before a pass; a fail on settled items alone still stands.'}</span></li>)}
      </ul></>}
      {p.warnings.length > 0 && <ul className="warning-list">{p.warnings.map(w => <li key={w}>{w}</li>)}</ul>}
    </section>

    <section className="panel"><h3>Group total income</h3><p className="hint">Revenue, other income and share of profit, from the audited accounts. Each part is mapped from a figure below, or confirmed as not shown in the report.</p>
      <table className="map-table ledger-table"><thead><tr><th>Part</th><th className="num">Amount</th><th>From</th><th></th></tr></thead><tbody>
        {Object.entries(p.denominator_components).map(([c, part]) => <tr key={c}>
          <td>{COMPONENT[c]}</td><td className="num">{part.status === 'mapped' ? money(part.amount, p.currency) : part.status === 'confirmed_absent' ? money('0', p.currency) : '—'}</td>
          <td>{part.status === 'mapped' ? part.fact_ids.map(id => snap.facts.find(f => f.id === id)?.label ?? id).join(' + ') : part.status === 'confirmed_absent' ? <>Not shown in the report: <span className="hint">{part.rationale}</span></> : part.waiting_for ? <span className="hint">Proposed: {part.waiting_for.map(id => snap.facts.find(f => f.id === id)?.label ?? id).join(' + ')} (decide below)</span> : <span className="inv-use inv-use-review">Missing</span>}</td>
          <td>{canEdit && part.status === 'missing' && !part.waiting_for && <button className="secondary small-button" onClick={() => open({ key: `component:${c}`, mode: 'reason', subject: `component:${c}`, action: 'confirm_absent', label: `Why the report shows no ${COMPONENT[c].toLowerCase()}` })}>Confirm none</button>}
            {canEdit && part.status === 'confirmed_absent' && <button className="text-button small" disabled={busy} onClick={() => void send([{ subject: `component:${c}`, action: 'reopen' }])}>Undo</button>}</td>
        </tr>)}
        <tr className="ledger-total"><td><b>Group total income</b></td><td className="num"><b>{money(p.denominator, p.currency)}</b></td><td colSpan={2}/></tr>
      </tbody></table>
      {Object.keys(COMPONENT).map(c => <div key={c}>{reasonEditor(`component:${c}`)}</div>)}
    </section>

    <section className="panel"><h3>Figures and treatments</h3><p className="hint">Audited figures. A treatment says which policy applies to which share of the figure; assessed non-compliant income is amount × share × policy factor.</p>
      <table className="map-table ledger-table"><thead><tr><th>Figure</th><th className="num">Amount</th><th>In total income</th><th>Treatment</th><th className="num">Assessed</th><th>Your decision</th><th></th></tr></thead>
        <tbody>{facts.map(factRow)}</tbody>
        <tfoot><tr className="ledger-total"><td colSpan={4}><b>Assessed non-compliant income</b></td><td className="num"><b>{money(p.numerator, p.currency)}</b></td><td colSpan={2}/></tr></tfoot></table>
    </section>

    {pendingPolicies.length > 0 && <section className="panel"><h3>Policies whose applicability you confirm</h3>
      <ul className="inv-open">{pendingPolicies.map(([id, a]) => <li key={id}><b>{policyTitle(id)} ({id}): {a.status === 'applies' ? 'applies' : a.status === 'does_not_apply' ? 'does not apply' : 'not confirmed'}</b>
        <span className="hint">{snap.policies[id]?.rule} {snap.policies[id]?.note}{a.rationale ? ` Your reason: ${a.rationale}` : ''}</span>
        {canEdit && <span className="ledger-actions">{a.status === 'unconfirmed' ? <>
          <button className="secondary small-button" onClick={() => open({ key: `policy:${id}`, mode: 'reason', subject: `policy:${id}`, action: 'applies', label: 'Why it applies to this report' })}>It applies</button>
          <button className="secondary small-button" onClick={() => open({ key: `policy:${id}`, mode: 'reason', subject: `policy:${id}`, action: 'does_not_apply', label: 'Why it does not apply' })}>It does not apply</button></>
          : <button className="text-button small" disabled={busy} onClick={() => void send([{ subject: `policy:${id}`, action: 'reopen' }])}>Undo</button>}</span>}
        {reasonEditor(`policy:${id}`)}</li>)}</ul></section>}

    {(snap.questions.length + snap.contradictions.length + checkItems.length + Object.keys(snap.acknowledgements).length) > 0 && <section className="panel"><h3>Questions and checks</h3>
      <ul className="inv-open">
        {[...snap.questions.map(q => ({ ...q, kind: 'question' })), ...snap.contradictions.map(x => ({ ...x, kind: 'contradiction' }))].map(q => <li key={q.id} className={q.status === 'closed' ? 'ledger-closed' : ''}>
          <b>{q.kind === 'question' ? 'Question' : 'Contradiction'} {q.id}: {q.text}</b>{q.why && <span className="hint">{q.why}</span>}
          {q.status === 'closed' ? <span>Your answer: {q.closed?.rationale}</span> : null}
          {canEdit && <span className="ledger-actions">{q.status === 'open'
            ? <button className="secondary small-button" onClick={() => open({ key: `${q.kind}:${q.id}`, mode: 'reason', subject: `${q.kind}:${q.id}`, action: 'close', label: 'Your answer' })}>Answer and close</button>
            : <button className="text-button small" disabled={busy} onClick={() => void send([{ subject: `${q.kind}:${q.id}`, action: 'reopen' }])}>Reopen</button>}</span>}
          {reasonEditor(`${q.kind}:${q.id}`)}</li>)}
        {checkItems.map(c => <li key={c.id} className="inv-conflict"><b>{ledger.checks[c.id] ?? c.id}</b><span className="hint">{c.text}</span>
          {canEdit && <span className="ledger-actions"><button className="secondary small-button" onClick={() => open({ key: `check:${c.id}`, mode: 'reason', subject: `check:${c.id}`, action: 'acknowledge', label: 'Why this does not change the result' })}>Acknowledge</button></span>}
          {reasonEditor(`check:${c.id}`)}</li>)}
        {Object.entries(snap.acknowledgements).map(([id, a]) => <li key={`ack-${id}`} className="ledger-closed"><b>{ledger.checks[id] ?? id}: acknowledged</b><span>Your reason: {a.rationale}</span>
          {canEdit && <span className="ledger-actions"><button className="text-button small" disabled={busy} onClick={() => void send([{ subject: `check:${id}`, action: 'reopen' }])}>Undo</button></span>}</li>)}
      </ul></section>}

    {disclosed.length > 0 && <section className="panel"><h3>Company’s own Shariah disclosure</h3><p className="hint">A cross-check only: it can make the screen stricter, never looser. Used as recorded unless you reject or correct it.</p>
      <table className="map-table ledger-table"><thead><tr><th>Line</th><th className="num">Amount</th><th>Company says</th><th>Your decision</th><th></th></tr></thead><tbody>
        {disclosed.map(f => [<tr key={f.id}><td>{f.label}<br/><span className="hint">{f.id} · page {f.value_page}</span> <button className="text-button small" onClick={() => onOpenEvidence(f.value_evidence_id)}>Show in PDF</button></td>
          <td className="num">{num(f.reviewed.amount)}<br/><span className="hint">{UNIT[f.reviewed.unit] ?? f.reviewed.unit}</span></td><td>{f.company_label.replaceAll('_', ' ')}</td>
          <td><span className={`ledger-state ${f.review.status}`}>{STATE[f.review.status]}</span>{f.review.rationale && <span className="hint"> {f.review.rationale}</span>}</td>
          <td>{canEdit && <span className="ledger-actions">{f.review.status === 'unreviewed'
            ? <><button className="secondary small-button" disabled={busy} onClick={() => void send([{ subject: `fact:${f.id}`, action: 'accept' }])}>Accept</button>
                <button className="secondary small-button" onClick={() => open({ key: `${f.id}:reject`, mode: 'reason', subject: `fact:${f.id}`, action: 'reject', label: 'Why this line is not used' })}>Reject</button></>
            : <button className="text-button small" disabled={busy} onClick={() => void send([{ subject: `fact:${f.id}`, action: 'reopen' }])}>Undo</button>}</span>}</td></tr>,
          editing?.key === `${f.id}:reject` && <tr key={`${f.id}-edit`} className="ledger-edit-row"><td colSpan={5}>{reasonEditor(`${f.id}:reject`)}</td></tr>])}
      </tbody></table></section>}

    {ledger.calculations.length > 0 && <section className="panel"><h3>Frozen versions</h3><p className="hint">Each version keeps the exact inputs it used and a fingerprint of its result. Replay recalculates it from those inputs, without the model, and checks that the result is identical.</p>
      <table className="map-table ledger-table"><thead><tr><th>Version</th><th>Result</th><th>From</th><th></th></tr></thead><tbody>
        {ledger.calculations.map(c => <tr key={c.version}><td>{c.version}<br/><span className="hint">{new Date(c.created_at).toLocaleString()}</span></td>
          <td>{outcomeText(c.screening_result)}{c.ratio_percent ? `, ${pct(c.ratio_percent)}` : ''}<br/><span className="hint" title={c.result_sha256}>Fingerprint {c.result_sha256.slice(0, 12)}…</span></td>
          <td>{c.trigger === 'workflow' ? 'Accepted review' : 'Recalculated'}, ledger revision {c.ledger_revision}</td>
          <td><button className="secondary small-button" onClick={() => void replay(c.version)}>Replay</button>
            <a className="text-link ledger-dossier-link" href={dossierUrl(assessmentId, c.version, 'html')} target="_blank" rel="noreferrer">Dossier ↗</a>
            {replays[c.version] && <span className={`ledger-replay ${replays[c.version].matches ? 'ok' : 'bad'}`}>{replays[c.version].matches ? 'Identical result' : `Differs: ${replays[c.version].differences.join(', ') || 'stored inputs were changed'}`}</span>}</td></tr>)}
      </tbody></table></section>}

    <details className="tech inv-details"><summary>Decision history ({ledger.history.length})</summary>
      {ledger.history.length === 0 ? <p className="muted">No decisions yet.</p> : <ol className="inv-plain">{ledger.history.map(h => <li key={h.id}>
        <span className="hint">#{h.id} · round {h.review_round} · {new Date(h.created_at).toLocaleString()}</span> <b>{h.action.replaceAll('_', ' ')}</b> {h.subject}{h.rationale && <>: {h.rationale}</>}</li>)}</ol>}
    </details>
  </section>
}

/** Where a frozen version's dossier is served: printable HTML, or the JSON file to keep and re-check. */
export function dossierUrl(assessmentId: string, version: number, form: 'html' | 'json') {
  return form === 'html' ? `/api/assessments/${assessmentId}/dossier.html?version=${version}` : `/api/assessments/${assessmentId}/dossier?version=${version}&download=true`
}

export function DossierLinks({ assessmentId, version }: { assessmentId: string; version: number }) {
  return <div className="dossier-links">
    <a className="button-link" href={dossierUrl(assessmentId, version, 'html')} target="_blank" rel="noreferrer">Open printable dossier</a>
    <a className="button-link secondary" href={dossierUrl(assessmentId, version, 'json')} download>Download dossier (JSON)</a>
    <span className="hint">The dossier lists every figure, decision and piece of evidence behind version {version}. The JSON file can be re-checked without this app's database.</span>
  </div>
}
