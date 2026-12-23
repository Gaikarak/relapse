import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { condition } from './describe'
import { CaseNotes } from './CaseNotes'
import { usePaced } from './hooks'
import { Benchmarks, HowItWorks, Memory, Pulse } from './panels'
import { Signature } from './Signature'
import type { Benchmark, SymptomGroup, View } from './types'

const Scene = lazy(() => import('./Scene'))

async function call(path: string, method = 'POST', body?: unknown) {
  const r = await fetch(path, { method, headers: { 'content-type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
  if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `The request failed (${r.status})`)
}

/** How much of the stage the dock and the pulse strip cover, so the scene can centre itself in what is left. */
function useCovered() {
  const dock = useRef<HTMLElement>(null), strip = useRef<HTMLElement>(null), lead = useRef<HTMLDivElement>(null), [size, setSize] = useState({ dock: 0, strip: 0 })
  const measure = useCallback(() => {
    const beside = matchMedia('(min-width: 60rem)').matches
    setSize({ dock: beside ? dock.current?.offsetWidth ?? 0 : 0, strip: beside ? strip.current?.offsetHeight ?? 0 : -((lead.current?.offsetTop ?? 0) + (lead.current?.offsetHeight ?? 0)) })
  }, [])
  useEffect(() => { addEventListener('resize', measure); return () => removeEventListener('resize', measure) }, [measure])
  return { dock, strip, lead, size, measure }
}

export default function App() {
  const [live, setLive] = useState<View | null>(null)
  const [online, setOnline] = useState(true)
  const [symptoms, setSymptoms] = useState<SymptomGroup[]>([])
  const [benchmarks, setBenchmarks] = useState<Benchmark[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const view = usePaced(live), covered = useCovered(), layout = view ? (view.current ? 'incident' : 'idle') : ''

  useEffect(() => {
    const stream = new EventSource('/api/stream')
    stream.onmessage = (m) => { setLive(JSON.parse(m.data)); setOnline(true) }
    stream.onerror = () => setOnline(false) // EventSource reconnects by itself
    fetch('/api/symptoms').then((r) => r.json()).then(setSymptoms).catch(() => setError('Could not load the list of failures. Reload the page.'))
    fetch('/api/benchmarks').then((r) => r.json()).then(setBenchmarks).catch(() => setBenchmarks([]))
    return () => stream.close()
  }, [])
  useEffect(covered.measure, [layout, covered.measure])

  const act = useCallback(async (work: () => Promise<void>) => {
    setError(''); setBusy(true)
    try { await work() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }, [])
  const breakShop = (fault: string | null) => act(() => call('/api/incidents', 'POST', { fault }))
  const decide = (approved: boolean, reason = '') => act(() => call(`/api/incidents/${view?.current?.id}/decision`, 'POST', { approved, reason }))

  if (!view) return <main className="loading" role="status">{online ? 'Opening the shop' : 'Cannot reach the server. Trying again.'}</main>
  const state = condition(view), idle = !view.current

  return (
    <>
      <div className={`stage ${state.tone}`}>
        <Suspense fallback={null}><Scene view={view} dock={covered.size.dock} strip={covered.size.strip} /></Suspense>
        <header>
          <p className="wordmark">Relapse</p>
          <p className={online ? 'live' : 'live off'}>{online ? 'Live' : 'Reconnecting'}{view.investigator.is_language_model && `, ${view.investigator.name}`}</p>
          <a href="#evidence">Does memory help?</a>
        </header>
        <div className="lead" ref={covered.lead}>
          {idle
            ? <><h1>Break it. Then break it again.</h1><p>Relapse is an on-call agent. It finds why this live shop failed, asks before it fixes anything, and gets there faster the second time.</p></>
            : <><h1 className="state" key={state.text}>{state.text}</h1><p>{view.current!.symptom}</p></>}
        </div>
        <Memory view={view} onForget={() => act(() => call('/api/memory', 'DELETE'))} />
        <main className="dock" ref={covered.dock}>
          {!online && <p className="notice" role="alert">Connection lost. Trying again.</p>}
          {error && <p className="notice" role="alert">{error} <button className="link" onClick={() => setError('')}>Dismiss</button></p>}
          <CaseNotes view={view} symptoms={symptoms} busy={busy || view.resetting} onBreak={breakShop} onDecide={decide} onReset={() => act(() => call('/api/reset'))} />
        </main>
        <Pulse view={view} state={state} frame={covered.strip} />
      </div>
      <div className="below" id="evidence">
        {benchmarks.length > 0 && <Benchmarks items={benchmarks} />}
        <HowItWorks />
      </div>
      <footer><Signature /></footer>
    </>
  )
}
