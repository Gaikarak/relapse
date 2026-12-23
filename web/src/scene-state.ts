// What the 3D scene shows, worked out from the live state. Pure, so it is tested without a GPU.
import type { Incident, Service, View } from './types.ts'
import { byCause, condition } from './describe.ts'

export type Place = Service | 'database' | 'bank'
export interface SceneState {
  tone: 'well' | 'ill' | 'watch'
  down: string[]
  suspect: Place | null
  cured: Place | null
  /** Where the agent is looking: one place, everything at once, or nothing. */
  focus: Place | 'all' | null
  check: string
  /** Changes whenever the ground should ripple: once when customers notice, once when the shop recovers. */
  shock: string
  second: number
  ok: number
  bad: number
  memories: string[]
  recalled: string[]
}

export function placeOf(tool: string, args: Record<string, string>): Place | 'all' {
  if (tool === 'database_check') return 'database'
  if (tool === 'bank_check') return 'bank'
  return (args.service as Service) ?? 'all'
}

export function sceneState(view: View, now: number): SceneState {
  const c: Incident | null = view.current, events = c?.events ?? []
  const check = events.findLast((e) => e.kind === 'check'), diagnosis = events.findLast((e) => e.kind === 'diagnosis')
  const recalled = events.find((e) => e.kind === 'recalled'), verified = events.findLast((e) => e.kind === 'verified')
  const working = c?.status === 'investigating', blamed = c && ['awaiting_approval', 'repairing'].includes(c.status) && diagnosis?.kind === 'diagnosis' ? diagnosis.service : null
  const beat = view.pulse.find((b) => b.t === -1) // the last full second
  return {
    tone: condition(view).tone,
    down: Object.entries(view.services).filter(([, s]) => s !== 'up').map(([name]) => name),
    suspect: blamed,
    cured: c?.status === 'resolved' && diagnosis?.kind === 'diagnosis' ? diagnosis.service : null,
    focus: blamed ?? (working ? (check?.kind === 'check' ? placeOf(check.tool, check.args) : 'all') : null),
    check: `${c?.id}-${check?.n ?? 0}-${blamed ?? ''}`,
    shock: verified?.kind === 'verified' && verified.recovered ? `${c!.id} recovered` : events.some((e) => e.kind === 'detected') ? `${c!.id} broke` : '',
    second: Math.floor(now / 1000),
    ok: beat?.ok ?? 0,
    bad: beat?.bad ?? 0,
    memories: byCause(view.memory.incidents).sort((a, b) => a.runs[0].at - b.runs[0].at).map((g) => g.cause),
    recalled: working && recalled?.kind === 'recalled' ? recalled.incidents.map((i) => i.cause) : [],
  }
}
