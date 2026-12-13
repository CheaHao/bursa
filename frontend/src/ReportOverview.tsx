import { useMemo, useState } from 'react'
import type { Coverage, PageInfo } from './evidence-types'

/** [1,2,3,7,9,10] -> "1–3, 7, 9–10" */
export function pageRanges(pages: number[]) {
  const sorted = [...new Set(pages)].sort((a, b) => a - b)
  const out: string[] = []
  for (let i = 0; i < sorted.length; i++) {
    const start = sorted[i]
    while (i + 1 < sorted.length && sorted[i + 1] === sorted[i] + 1) i++
    out.push(sorted[i] === start ? `${start}` : `${start}–${sorted[i]}`)
  }
  return out.join(', ')
}

const PAGE_STATUS: Record<string, string> = {
  successful: 'Read fully', blank: 'Blank', partial: 'Partly read', unsupported: 'Not readable (scan)', failed: 'Failed',
}

/** One cell per page, coloured by extraction status; gaps grouped by reason. */
export function PageMap({ pages, current, onOpen }: { pages: PageInfo[]; current: number; onOpen: (page: number) => void }) {
  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const p of pages) c[p.status] = (c[p.status] ?? 0) + 1
    return c
  }, [pages])
  const byReason = useMemo(() => {
    const groups = new Map<string, number[]>()
    for (const p of pages) {
      if (p.status === 'successful' || !p.reason) continue
      for (const reason of p.reason.split(' | ')) groups.set(reason, [...(groups.get(reason) ?? []), p.page])
    }
    return [...groups.entries()].sort((a, b) => b[1].length - a[1].length)
  }, [pages])
  return <div className="page-map">
    <div className="legend" aria-hidden="true">{Object.keys(PAGE_STATUS).filter(s => counts[s]).map(s => <span key={s}><i className={`swatch page-${s}`}/>{PAGE_STATUS[s]} <b className="count">{counts[s]}</b></span>)}</div>
    <div className="page-cells" role="group" aria-label="Pages by extraction status">
      {pages.map(p => <button key={p.page} className={`page-cell page-${p.status} ${p.page === current ? 'current' : ''}`}
        title={`Page ${p.page}: ${PAGE_STATUS[p.status] ?? p.status}${p.rotation ? `, rotated ${p.rotation}°` : ''}${p.reason ? `\n${p.reason.split(' | ').join('\n')}` : ''}`}
        aria-label={`Page ${p.page}, ${PAGE_STATUS[p.status] ?? p.status}`} onClick={() => onOpen(p.page)}>{p.page}</button>)}
    </div>
    {byReason.length > 0 && <table className="gap-table"><thead><tr><th>Why pages are not fully read</th><th>Pages</th></tr></thead><tbody>
      {byReason.map(([reason, list]) => <tr key={reason}><td>{reason}</td><td><span className="count">{list.length}</span> <span className="hint">({pageRanges(list)})</span></td></tr>)}
    </tbody></table>}
  </div>
}

export const TIERS = [
  ['relevant', 'Relevant', 'Income itself or how it is earned'],
  ['context', 'Context', 'Needed to read income correctly, e.g. units, accounting policies'],
  ['uncertain', 'Uncertain', 'Might involve income; needs a closer look'],
  ['apparently_unrelated', 'Unrelated', 'Not about income'],
  ['excluded_duplicate', 'Skipped: duplicate', 'Same text already reviewed in Docling’s version of the page'],
  ['excluded_furniture', 'Skipped: repeated header', 'Short text repeated on 5+ pages, e.g. running headers'],
  ['unreviewed', 'Not reviewed', 'The model’s answer left this out'],
] as const
const tierClass = (c: string) => c.startsWith('excluded_') ? 'excluded' : c === 'apparently_unrelated' ? 'unrelated' : c
export const tierLabel = (c: string) => TIERS.find(t => t[0] === c)?.[1] ?? c.replaceAll('_', ' ')

/** Stacked bar of review results with an exact-count legend. */
export function CoverageBar({ coverage }: { coverage: Coverage }) {
  const counts = TIERS.map(([key, name, help]) => ({ key, name, help, n: coverage.items.filter(i => i.classification === key).length })).filter(t => t.n)
  const total = counts.reduce((a, t) => a + t.n, 0) || 1
  return <div className="coverage-bar-wrap">
    <div className="coverage-bar" role="img" aria-label={counts.map(t => `${t.name}: ${t.n}`).join(', ')}>
      {counts.map(t => <span key={t.key} className={`tier-${tierClass(t.key)}`} style={{ flexGrow: t.n }} title={`${t.name}: ${t.n}`}/>)}
    </div>
    <ul className="tier-legend">{counts.map(t => <li key={t.key}><i className={`swatch tier-${tierClass(t.key)}`}/><span><b>{t.name}</b> <span className="count">{t.n.toLocaleString()}</span> <span className="hint">({Math.round(100 * t.n / total)}%)</span><br/><span className="hint">{t.help}</span></span></li>)}</ul>
  </div>
}

/** One cell per model batch; counts by status. */
export function BatchStrip({ batches }: { batches: Coverage['batches'] }) {
  if (!batches.length) return null
  const counts: Record<string, number> = {}
  for (const b of batches) counts[b.status] = (counts[b.status] ?? 0) + 1
  return <div className="batch-strip">
    <p className="hint">Model requests: {Object.entries(counts).map(([s, n]) => `${n} ${s}`).join(', ')} of {batches.length}</p>
    <div className="batch-cells">{batches.map(b => <span key={b.id} className={`batch-cell batch-${b.status}`} title={`Batch ${b.ordinal + 1}: ${b.status}`}/>)}</div>
  </div>
}

/** Review ledger, filterable by tier; every row stays reachable. */
export function Ledger({ items, onOpen }: { items: Coverage['items']; onOpen: (evidenceId: string) => void }) {
  const [tier, setTier] = useState<string>('relevant')
  const [shown, setShown] = useState(100)
  const rows = tier === 'all' ? items : items.filter(i => i.classification === tier)
  const present = TIERS.filter(([key]) => items.some(i => i.classification === key))
  return <div className="ledger">
    <label className="inline-label">Show<select value={tier} onChange={e => { setTier(e.target.value); setShown(100) }}>
      {present.map(([key, name]) => <option key={key} value={key}>{name} ({items.filter(i => i.classification === key).length.toLocaleString()})</option>)}
      <option value="all">All ({items.length.toLocaleString()})</option>
    </select></label>
    <ol className="ledger-rows">{rows.slice(0, shown).map(item => <li key={item.evidence_id}>
      {tier === 'all' && <span className={`tier-chip tier-${tierClass(item.classification)}`}>{tierLabel(item.classification)}</span>}
      <p>{item.reason}</p>
      <button className="text-button small" title={`Evidence ID ${item.evidence_id}`} onClick={() => onOpen(item.evidence_id)}>Show source</button>
    </li>)}</ol>
    {rows.length > shown && <button className="secondary small-button" onClick={() => setShown(n => n + 200)}>Show 200 more ({(rows.length - shown).toLocaleString()} left)</button>}
    {!rows.length && <p className="muted">Nothing in this group.</p>}
  </div>
}
