import { useEffect, useRef, useState } from 'react'
import { cap, checkLabel, finding, firstTime, plain } from './describe'
import { calm } from './hooks'
import type { Incident, PastCase, RunEvent, SymptomGroup, View } from './types'

interface Props {
  view: View; symptoms: SymptomGroup[]; busy: boolean
  onBreak: (fault: string | null) => void; onDecide: (approved: boolean, reason?: string) => void; onReset: () => void
}

export function CaseNotes({ view, symptoms, busy, onBreak, onDecide, onReset }: Props) {
  const c = view.current, end = useRef<HTMLDivElement>(null), count = c?.events.length ?? 0
  useEffect(() => {
    const box = end.current?.closest('.trace')
    box?.scrollTo({ top: box.scrollHeight, behavior: calm() ? 'auto' : 'smooth' })
  }, [count, c?.status])
  if (!c) return <Picker symptoms={symptoms} busy={busy} onBreak={onBreak} />
  const over = c.status === 'resolved' || c.status === 'unresolved'
  return (
    <>
      <section className="trace" tabIndex={0} aria-label="What the agent did">
        <ol className="notes">
          {c.events.map((e) => <Note key={e.n} e={e} />)}
          {c.status === 'breaking' && <li className="working">Breaking the shop, waiting for customers to notice</li>}
          {c.status === 'investigating' && <li className="working">Choosing the next check</li>}
          {c.status === 'repairing' && <li className="working">Applying the fix and placing test orders</li>}
        </ol>
        <div ref={end} />
      </section>
      {c.status === 'awaiting_approval' && <Approval incident={c} busy={busy} onDecide={onDecide} />}
      {over && <Outcome incident={c} cases={view.memory.incidents} busy={busy} onBreak={onBreak} onReset={onReset} />}
    </>
  )
}

function Picker({ symptoms, busy, onBreak }: Pick<Props, 'symptoms' | 'busy' | 'onBreak'>) {
  return (
    <section className="picker">
      <h2>Choose what customers will notice</h2>
      <p>The agent sees only the symptom. Most have more than one possible cause.</p>
      <ul>
        {symptoms.map((s) => (
          <li key={s.symptom}>
            <button disabled={busy} onClick={() => onBreak(s.faults[Math.floor(Math.random() * s.faults.length)])}>
              {s.symptom}<small>{s.faults.length > 1 ? `${s.faults.length} causes` : '1 cause'}</small>
            </button>
          </li>
        ))}
      </ul>
      <button className="primary break" disabled={busy} onClick={() => onBreak(null)}>Surprise me</button>
    </section>
  )
}

function Note({ e }: { e: RunEvent }) {
  switch (e.kind) {
    case 'detected': return <li className="bad"><b>Customers notice</b><span>{cap(e.text)}. {Math.round(e.success_rate * 100)}% of checkouts work.</span></li>
    case 'recalled': return e.incidents.length
      ? <li className="memory"><b>This looks familiar</b><span>{e.incidents.map((i) => plain(i.cause)).join(', ')} caused the same symptom before. The agent will test that first.</span></li>
      : <li><b>Nothing similar on record</b><span>The agent starts from scratch.</span></li>
    case 'check': return (
      <li className={e.result.error ? 'check bad' : 'check'}>
        <details><summary><b>{checkLabel(e.tool, e.args)}</b><span>{finding(e.tool, e.result)}</span><small>{e.id}</small></summary>{e.why && <p>{e.why}</p>}<pre tabIndex={0}>{JSON.stringify(e.result, null, 2)}</pre></details>
      </li>)
    case 'diagnosis': return <li className="found"><b>Diagnosis: {plain(e.cause).toLowerCase()}</b><span>{e.explanation} Proven by {e.evidence.join(' and ')}.</span></li>
    case 'approved': return <li className="good"><b>Approved</b><span>A person allowed the fix.</span></li>
    case 'rejected': return <li className="bad"><b>Rejected</b><span>{e.reason}</span></li>
    case 'repairing': return <li><b>{e.fix}</b></li>
    case 'repair_refused': return <li className="bad"><b>The fix could not be applied</b><span>{e.reason}</span></li>
    case 'verified': return e.recovered
      ? <li className="good"><b>The shop recovered</b><span>{Math.round(e.success_rate * 100)}% of test orders worked.</span></li>
      : <li className="bad"><b>Still broken</b><span>{Math.round(e.success_rate * 100)}% of test orders worked. That fix was not the answer.</span></li>
    case 'remembered': return <li className="memory"><b>Remembered</b><span>Next time, the agent knows which checks settled it.</span></li>
    case 'gave_up': return <li className="bad"><b>The agent stopped</b><span>{e.reason}</span></li>
  }
}

function Approval({ incident, busy, onDecide }: { incident: Incident; busy: boolean; onDecide: Props['onDecide'] }) {
  const d = incident.events.findLast((e) => e.kind === 'diagnosis')
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  if (d?.kind !== 'diagnosis') return null
  return (
    <div className="approval" role="group" aria-label="Your decision">
      <h3>{d.fix.text}?</h3>
      <p>Nothing changes until you approve.</p>
      {rejecting
        ? <form onSubmit={(e) => { e.preventDefault(); onDecide(false, reason) }}>
            <label htmlFor="reason">What did the agent get wrong?</label>
            <input id="reason" autoFocus maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
            <button className="primary" disabled={busy}>Reject and keep looking</button> <button type="button" className="link" onClick={() => setRejecting(false)}>Back</button>
          </form>
        : <><button className="primary" disabled={busy} onClick={() => onDecide(true)}>Approve the fix</button> <button disabled={busy} onClick={() => setRejecting(true)}>Reject</button></>}
    </div>
  )
}

function Outcome({ incident: c, cases, busy, onBreak, onReset }: { incident: Incident; cases: PastCase[]; busy: boolean; onBreak: Props['onBreak']; onReset: () => void }) {
  const truth = c.truth!
  const said = c.events.findLast((e) => e.kind === 'diagnosis')
  const right = said?.kind === 'diagnosis' && said.cause === truth.cause
  const before = c.status === 'resolved' ? firstTime(c, cases) : null
  return (
    <div className="outcome">
      <h3>{c.status === 'resolved' ? (right ? 'Solved, and the diagnosis was right' : 'Recovered, but the diagnosis was wrong') : 'Not solved'}</h3>
      <p>The planted cause was: {plain(truth.cause).toLowerCase()}.</p>
      {before && <Compare before={before} now={c} />}
      <div className="next">
        {c.status === 'resolved' && <button className="primary" disabled={busy} onClick={() => onBreak(truth.fault)}>Break it the same way again</button>}
        {c.status === 'resolved' && truth.lookalike && <button disabled={busy} onClick={() => onBreak(truth.lookalike)}>Try the lookalike</button>}
        <button className={c.status === 'resolved' ? 'link' : 'primary'} disabled={busy} onClick={onReset}>{c.status === 'resolved' ? 'Choose another failure' : 'Reset the shop'}</button>
      </div>
      {c.status === 'resolved' && truth.lookalike && <p className="hint">The lookalike has the same symptom and a different cause. It tests whether memory helps or misleads.</p>}
    </div>
  )
}

function Compare({ before, now }: { before: PastCase; now: Incident }) {
  const rows: [string, number, number, (n: number) => string][] = [
    ['checks', before.steps, now.checks ?? 0, String],
    ['seconds', before.seconds, now.seconds ?? 0, (n) => n.toFixed(1)],
  ]
  if (now.usage?.tokens_in) rows.push(['tokens', before.tokens, now.usage.tokens_in + now.usage.tokens_out, (n) => n.toLocaleString()])
  return (
    <table className="compare">
      <thead><tr><th scope="col"><span className="sr">Measure</span></th><th scope="col">First time</th><th scope="col">This time</th></tr></thead>
      <tbody>
        {rows.map(([label, a, b, show]) => {
          const max = Math.max(a, b, 0.001)
          return <tr key={label}><th scope="row">{label}</th>
            <td>{show(a)}<i style={{ width: `${(a / max) * 100}%` }} /></td><td className="now">{show(b)}<i style={{ width: `${(b / max) * 100}%` }} /></td></tr>
        })}
      </tbody>
    </table>
  )
}
