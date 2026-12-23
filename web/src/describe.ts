// Turns raw check results into one plain sentence each. Pure functions, covered by test/describe.test.ts.
import type { Beat, Incident, PastCase, View } from './types.ts'

export const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)
export const plain = (id: string) => cap(id.replace(/_/g, ' '))

const LABEL: Record<string, string> = {
  service_health: 'Which services respond?', recent_changes: 'What changed recently?',
  database_check: 'Is the database healthy?', bank_check: 'How fast is the bank?',
}
export function checkLabel(tool: string, args: Record<string, string> = {}): string {
  const s = args.service
  if (tool === 'service_logs') return `What is ${s} logging?`
  if (tool === 'service_config') return `Are the ${s} settings right?`
  if (tool === 'service_metrics') return `How is ${s} performing?`
  return LABEL[tool] ?? plain(tool)
}

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export function finding(tool: string, r: Record<string, any>): string {
  if (r.error) return cap(String(r.error))
  switch (tool) {
    case 'service_health': {
      const down = Object.keys(r).filter((k) => r[k] !== 'up')
      return down.length ? `${down.map(cap).join(' and ')} not responding` : 'All four respond'
    }
    case 'recent_changes': return r.changes?.length ? r.changes.map((c: any) => c.summary).join('; ') : 'Nothing changed'
    case 'service_logs': {
      const p = r.problems ?? []
      return p.length ? cap(p.map((x: any) => `${x.message}${x.status ? ` with ${x.status}` : ''}${x.missing ? ` (missing ${x.missing.join(', ')})` : ''}, ${plural(x.count, 'time')}`).join('; ')) : 'No problems logged'
    }
    case 'service_config': {
      const off = Object.entries<any>(r.settings ?? {}).filter(([, v]) => v.changed)
      return off.length ? off.map(([k, v]) => (v.current === 'hidden' ? `${k} was changed` : `${k} is ${v.current}, was ${v.last_known_good}`)).join('; ') : 'Everything matches the last known good settings'
    }
    case 'service_metrics': return `${plural(r.requests, 'request')} in ${r.window_s} s, slowest 5% take ${r.p95_ms ?? 0} ms or more`
    case 'database_check': {
      const out = [r.indexes_on_movements?.length ? 'Index in place' : r.indexes_on_movements ? 'The stock index is missing' : 'The database is locked']
      if (r.running_jobs?.length) out.push(`${r.running_jobs.join(', ')} is running`)
      if (r.lock_wait_ms > 100) out.push(`waited ${r.lock_wait_ms} ms for a lock`)
      return out.join('; ')
    }
    case 'bank_check': return Object.entries<any>(r).map(([k, v]) => `${k} answers in ${v.ms} ms`).join(', ').replace(/^./, (c) => c.toUpperCase())
    default: return ''
  }
}

/** The heartbeat: a blip up for a second of good checkouts, a red blip down for failures, flat when nothing came in. */
export function heartbeat(beats: Beat[], width: number, height: number, seconds = 90): { good: string; bad: string } {
  const mid = height * 0.6, step = width / seconds, byT = new Map(beats.map((b) => [b.t, b]))
  let good = `M0 ${mid}`, bad = ''
  for (let i = 0; i < seconds; i++) {
    const x = i * step, b = byT.get(i - seconds + 1), at = (f: number) => (x + step * f).toFixed(1)
    if (b?.ok) {
      const h = Math.min(1, 0.35 + b.ok / 8) * mid * 0.85
      good += `L${at(0.2)} ${mid}L${at(0.38)} ${(mid - h).toFixed(1)}L${at(0.58)} ${(mid + h * 0.28).toFixed(1)}L${at(0.75)} ${mid}`
    }
    good += `L${at(1)} ${mid}`
    if (b?.bad) bad += `M${at(0.2)} ${mid}L${at(0.5)} ${(mid + Math.min(1, 0.4 + b.bad / 8) * (height - mid) * 0.9).toFixed(1)}L${at(0.8)} ${mid}`
  }
  return { good, bad }
}

export function condition(v: View): { tone: 'well' | 'ill' | 'watch'; text: string } {
  if (v.resetting) return { tone: 'watch', text: 'The shop is restarting' }
  const s = v.current?.status
  if (s === 'awaiting_approval') return { tone: 'watch', text: 'The agent needs your decision' }
  if (s === 'repairing') return { tone: 'watch', text: 'Fix in progress' }
  if (s === 'investigating') return { tone: 'ill', text: 'The agent is investigating' }
  if (s === 'breaking') return { tone: 'ill', text: 'Something just broke' }
  if (s === 'unresolved') return { tone: 'ill', text: 'Not solved' }
  const { success_rate: ok, p95_ms: ms } = v.vitals
  if (ok !== null && (ok < 0.95 || (ms ?? 0) > 700)) return { tone: 'watch', text: 'Recovering' }
  return { tone: 'well', text: 'The shop is healthy' }
}

/** Remembered incidents grouped by cause, most recent group first. `runs` is oldest first. */
export function byCause(cases: PastCase[]): { cause: string; runs: PastCase[] }[] {
  const groups = new Map<string, PastCase[]>()
  for (const c of [...cases].sort((a, b) => b.at - a.at)) groups.set(c.cause, [c, ...(groups.get(c.cause) ?? [])])
  return [...groups].map(([cause, runs]) => ({ cause, runs }))
}

/** The first time this cause was ever solved, for the comparison with the run on screen. */
export const firstTime = (current: Incident, cases: PastCase[]): PastCase | null =>
  byCause(cases).find((g) => g.cause === current.truth?.cause)?.runs.find((r) => r.id !== current.id) ?? null
