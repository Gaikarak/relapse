import { useEffect, useState } from 'react'
import type { View } from './types'

export const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches

/** Reveals new events one at a time, so a burst of quick checks can be followed by eye. Timings shown are always the server's. */
export function usePaced(view: View | null, gap = 260): View | null {
  const [shown, setShown] = useState<{ id: string; n: number }>({ id: '', n: 0 })
  const c = view?.current, total = c?.events.length ?? 0, id = c?.id ?? ''
  useEffect(() => {
    if (!id) return
    if (shown.id !== id) return setShown({ id, n: shown.id === '' || calm() ? total : 0 }) // a page opened mid-incident starts caught up
    if (shown.n >= total) return
    const timer = setTimeout(() => setShown({ id, n: calm() ? total : shown.n + 1 }), gap)
    return () => clearTimeout(timer)
  }, [id, total, shown, gap])
  if (!view || !c) return view
  const n = shown.id === id ? shown.n : 0
  if (n >= total) return view
  const events = c.events.slice(0, n), fixing = events.some((e) => e.kind === 'approved')
  return { ...view, current: { ...c, events, status: n === 0 ? 'breaking' : fixing ? 'repairing' : 'investigating' } }
}
