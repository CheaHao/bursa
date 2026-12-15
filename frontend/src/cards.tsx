import type { ReactNode } from 'react'
import type { Policy } from './LedgerView'
import './cards.css'

/** The colour of a "how it counts" box: allowed, not allowed, partly, or no suggestion. Shared with the Admin view. */
export function toneOf(policies: (Policy | undefined)[] | undefined): 'ok' | 'bad' | 'part' | 'none' {
  if (!policies?.length || policies.some(x => !x)) return 'none'
  const factors = policies.map(x => Number(x!.factor))
  if (factors.every(x => x === 0)) return 'ok'
  if (factors.every(x => x === 1)) return 'bad'
  return 'part'
}

export type SumRow = { key: string; name: string; source?: ReactNode; amount: ReactNode; action?: ReactNode; edit?: ReactNode; state?: string }
/** A short sum: one line per part (name and where it comes from on the left, the amount on the right), then the total. */
export function SumTable({ label, rows, total, empty }: { label: string; rows: SumRow[]; total?: { name: string; amount: ReactNode; note?: ReactNode }; empty?: string }) {
  const actions = rows.some(r => r.action)
  if (!rows.length && empty) return <p className="muted">{empty}</p>
  return <table className="sum-table" aria-label={label}>
    <tbody>{rows.flatMap(r => [<tr key={r.key} className={r.state}>
      <th scope="row"><span className="sum-name">{r.name}</span>{r.source && <span className="sum-src">{r.source}</span>}</th>
      <td className="sum-amount">{r.amount}</td>
      {actions && <td className="sum-act">{r.action}</td>}
    </tr>, r.edit ? <tr key={`${r.key}-edit`} className="sum-edit"><td colSpan={actions ? 3 : 2}>{r.edit}</td></tr> : null])}</tbody>
    {total && <tfoot><tr>
      <th scope="row"><span className="sum-name">{total.name}</span>{total.note && <span className="sum-src">{total.note}</span>}</th>
      <td className="sum-amount">{total.amount}</td>{actions && <td/>}</tr></tfoot>}
  </table>
}
export const Tag = ({ tone, children }: { tone: 'warn' | 'bad' | 'quiet'; children: ReactNode }) => <span className={`tag ${tone}`}>{children}</span>

