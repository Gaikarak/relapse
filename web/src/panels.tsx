import { useState, type RefObject } from 'react'
import { byCause, condition, heartbeat, plain, plural } from './describe'
import type { Benchmark, View } from './types'

export function Pulse({ view, state, frame }: { view: View; state: ReturnType<typeof condition>; frame: RefObject<HTMLElement | null> }) {
  const { good, bad } = heartbeat(view.pulse, 1200, 90)
  const { success_rate: ok, p95_ms: ms } = view.vitals
  return (
    <section className="pulse" ref={frame} aria-label="Live checkouts">
      <p className="sr" role="status">{state.text}</p>
      <dl>
        <div><dt>Checkouts working</dt><dd className={ok !== null && ok < 0.95 ? 'hurt' : ''}>{ok === null ? '–' : `${Math.round(ok * 100)}%`}</dd></div>
        <div><dt>Slowest 5% take</dt><dd className={(ms ?? 0) > 700 ? 'hurt' : ''}>{ms === null ? '–' : `${(ms / 1000).toFixed(2)} s`}</dd></div>
      </dl>
      <svg viewBox="0 0 1200 90" preserveAspectRatio="none" role="img" aria-label="Checkouts over the last 90 seconds. Blips up worked, red blips down failed.">
        <path className="good" d={good} vectorEffect="non-scaling-stroke" />
        <path className="bad" d={bad} vectorEffect="non-scaling-stroke" />
      </svg>
    </section>
  )
}

export function Memory({ view, onForget }: { view: View; onForget: () => void }) {
  const [sure, setSure] = useState(false)
  const cases = view.memory.incidents, groups = byCause(cases)
  return (
    <section className="known" aria-label="Memory">
      <h2>{cases.length ? `Remembers ${plural(groups.length, 'failure')}` : 'Remembers nothing yet'}</h2>
      {cases.length === 0
        ? <p>A star appears here when you approve a fix and the shop recovers.</p>
        : <>
            <ul>
              {groups.map(({ cause, runs }) => (
                <li key={cause}><b>{plain(cause)}</b> <span>{runs.length === 1 ? `${plural(runs[0].steps, 'check')}` : `${plural(runs[0].steps, 'check')}, then ${runs.at(-1)!.steps}`}</span></li>))}
            </ul>
            {sure
              ? <p>Forget {plural(cases.length, 'incident')}? <button className="link danger" onClick={() => { onForget(); setSure(false) }}>Forget</button> <button className="link" onClick={() => setSure(false)}>Keep</button></p>
              : <button className="link" onClick={() => setSure(true)}>Forget everything</button>}
          </>}
    </section>
  )
}

const pct = (n: number) => `${Math.round(n * 100)}%`

export function Benchmarks({ items }: { items: Benchmark[] }) {
  return (
    <section className="bench">
      <h2>Does memory help, or mislead?</h2>
      <p>Each trial breaks the shop, lets the agent learn, then breaks it again: the same way, or with a lookalike that has the same symptom and a different cause.</p>
      {items.map((b) => {
        const most = Math.max(...Object.values(b.summary).flatMap((arms) => Object.values(arms).map((a) => a.mean_checks)))
        return (
          <div className="scroll" key={b.investigator} tabIndex={0} role="region" aria-label={`Results for ${b.investigator}`}>
            <table>
              <caption>{b.is_language_model ? `${b.investigator}, ${b.date}` : `Scripted runbook, ${b.date}`}</caption>
              <thead><tr><th>Second incident</th><th>Memory</th><th className="wide">Checks needed</th><th>Right cause</th><th>Right fix</th><th>Trials</th>{b.is_language_model && <><th>Tokens</th><th>Cost</th></>}</tr></thead>
              <tbody>
                {Object.entries(b.summary).flatMap(([kind, arms]) => Object.entries(arms).map(([arm, s]) => (
                  <tr key={kind + arm} className={arm === 'memory' ? 'with' : ''}><td>{kind === 'repeat' ? 'Same failure' : 'Lookalike'}</td><td>{arm === 'memory' ? 'On' : 'Off'}</td>
                    <td><i style={{ width: `${(s.mean_checks / most) * 75}%` }} />{s.mean_checks.toFixed(1)}</td><td>{pct(s.cause_accuracy)}</td><td>{pct(s.fix_accuracy)}</td><td>{s.n}</td>
                    {b.is_language_model && <><td>{Math.round(s.mean_tokens).toLocaleString()}</td><td>${s.mean_cost_usd.toFixed(4)}</td></>}</tr>)))}
              </tbody>
            </table>
          </div>)
      })}
    </section>
  )
}

const STEPS: [string, string, string][] = [
  ['Recall', 'memory', 'Looks for past incidents with the same symptom. They are suspects, never answers.'],
  ['Investigate', 'agent', 'Runs one read-only check at a time: health, logs, settings, database, bank.'],
  ['Ask', 'agent', 'Names the cause, cites the checks that prove it, and proposes one fix. Then it waits for you.'],
  ['Repair', 'ice', 'Carries out only the fix you approved, from a fixed list of six.'],
  ['Verify', 'well', 'Places 40 test orders. A restart that only hides a leak fails here.'],
  ['Remember', 'memory', 'Stores the incident only if the shop really recovered.'],
]

export function HowItWorks() {
  return (
    <section className="how">
      <h2>What happens when it breaks</h2>
      <ol>{STEPS.map(([name, hue, text]) => <li key={name} className={hue}><h3>{name}</h3><p>{text}</p></li>)}</ol>
      <p className="real">The failures are real: a dropped index, a crashed process, a lock that is actually held. The causes are planted, so every answer can be checked.</p>
    </section>
  )
}
