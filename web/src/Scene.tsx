import { useEffect, useRef, useState } from 'react'
import { plain } from './describe'
import { calm } from './hooks'
import { sceneState } from './scene-state'
import { Theatre } from './theatre'
import type { View } from './types'

const PLACES = ['storefront', 'orders', 'inventory', 'payments', 'database', 'bank']

export default function Scene({ view, dock, strip }: { view: View; dock: number; strip: number }) {
  const canvas = useRef<HTMLCanvasElement>(null), labels = useRef(new Map<string, HTMLElement>()), theatre = useRef<Theatre | null>(null)
  const [failed, setFailed] = useState(false)
  const state = sceneState(view, Date.now())

  useEffect(() => {
    try { theatre.current = new Theatre(canvas.current!, labels.current, calm()) } catch { setFailed(true) } // no WebGL: the panels still tell the whole story
    return () => { theatre.current?.dispose(); theatre.current = null }
  }, [])
  useEffect(() => theatre.current?.setInset(dock, strip), [dock, strip])
  useEffect(() => theatre.current?.update(state))

  const hold = (key: string) => (el: HTMLElement | null) => { if (el) labels.current.set(key, el); else labels.current.delete(key) }
  return (
    <div className="scene" aria-hidden="true" style={strip < 0 ? { height: 256 - strip } : undefined}>
      <canvas ref={canvas} />
      {!failed && PLACES.map((p) => {
        const mark = state.down.includes(p) ? 'down' : state.suspect === p ? 'suspect' : state.cured === p ? 'cured' : state.focus === p ? 'looking' : ''
        return <span key={p} ref={hold(p)} className={`tag ${mark}`}>{p}{mark && <em>{{ down: 'not responding', suspect: 'suspected', cured: 'fixed', looking: 'checking' }[mark]}</em>}</span>
      })}
      {!failed && state.memories.map((m) => <span key={m} ref={hold(m)} className={`tag star ${state.recalled.includes(m) ? 'lit' : ''}`}>{plain(m)}</span>)}
    </div>
  )
}
