import { useCallback, useEffect, useRef, useState } from 'react'
import { API_BASE } from '../lib/api'

export type SourceRange = [number, number]
interface Block { index: number; start: number; end: number }
interface ContextInfo { start: number; end: number; duration: number; blocks?: Block[] }
interface TimelineWindow { start: number; span: number }

function timecode(t: number): string {
  const centiseconds = Math.round(t * 100)
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${pad(Math.floor(centiseconds / 360000))}:${pad(Math.floor(centiseconds / 6000) % 60)}:${pad(Math.floor(centiseconds / 100) % 60)}.${pad(centiseconds % 100)}`
}

export default function LocalShortsContext({ clipId, busy, onExpand }: {
  clipId: number
  busy: boolean
  onExpand: (ranges: SourceRange[]) => Promise<number>
}): JSX.Element {
  const [open, setOpen] = useState(false)
  const [info, setInfo] = useState<ContextInfo | null>(null)
  const [ranges, setRanges] = useState<SourceRange[]>([])
  const [markIn, setMarkIn] = useState<number | null>(null)
  const [markOut, setMarkOut] = useState<number | null>(null)
  const [cursor, setCursor] = useState(0)
  const [block, setBlock] = useState<Block>()
  const [speed, setSpeed] = useState(1)
  const [reload, setReload] = useState(0)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const [jobId, setJobId] = useState<number | null>(null)
  const [viewport, setViewport] = useState<TimelineWindow | null>(null)
  const video = useRef<HTMLVideoElement>(null)
  const timeline = useRef<HTMLDivElement>(null)
  const destination = useRef<{ time: number; play: boolean } | null>(null)
  const previewEnd = useRef<number | null>(null)
  const api = `${API_BASE}/localshorts/context/${clipId}`
  const duration = info?.duration ?? 0
  const span = Math.min(duration, viewport?.span ?? duration)
  const from = Math.min(viewport?.start ?? 0, Math.max(0, duration-span))
  const to = from+span
  const zoomed = span < duration

  const zoomAt = useCallback((factor: number, anchor: number, fraction = .5): void => {
    if (duration <= 0) return
    setViewport(current => {
      const next = Math.min(duration, Math.max(Math.min(2,duration),(current?.span ?? duration)*factor))
      if (next >= duration) return null
      return { span:next, start:Math.max(0,Math.min(duration-next,anchor-next*fraction)) }
    })
  }, [duration])

  useEffect(() => {
    const element = timeline.current
    if (!element || !open || !span) return
    const wheel = (event: WheelEvent): void => {
      if ((!event.ctrlKey && !event.metaKey) || !event.deltaY) return
      const bounds = element.getBoundingClientRect()
      if (!bounds.width) return
      event.preventDefault()
      const fraction = Math.max(0, Math.min(1, (event.clientX-bounds.left)/bounds.width))
      zoomAt(event.deltaY < 0 ? .7 : 1/.7, from+span*fraction, fraction)
    }
    element.addEventListener('wheel',wheel,{passive:false})
    return () => element.removeEventListener('wheel',wheel)
  }, [open,from,span,zoomAt])

  const reveal = (time: number): void => {
    setViewport(current => {
      if (!current || (time >= current.start && time <= current.start+current.span)) return current
      return { ...current, start:Math.max(0,Math.min(duration-current.span,time-current.span/2)) }
    })
  }

  useEffect(() => {
    if (!open) return
    let active = true
    setMessage('')
    fetch(`${api}/timeline`).then(async response => {
      if (!response.ok) throw new Error(await response.text())
      return response.json() as Promise<ContextInfo>
    }).then(timeline => {
      if (!active) return
      const current = timeline.blocks?.find(b => b.start <= timeline.start && timeline.start < b.end)
      const initialBlock = current ?? timeline.blocks?.[0]
      const start = initialBlock && !current ? initialBlock.start : timeline.start
      destination.current = { time: start, play: false }
      setCursor(start)
      setBlock(initialBlock)
      setInfo(timeline)
      setViewport(current => current && current.span < timeline.duration
        ? { ...current, start:Math.max(0,Math.min(timeline.duration-current.span,start-current.span/2)) }
        : null)
    }).catch(error => { if (active) setMessage(String(error)) })
    return () => { active = false }
  }, [open, api, reload])

  useEffect(() => { if (video.current) video.current.playbackRate = speed }, [speed, info])
  useEffect(() => {
    if (jobId === null) return
    let active = true
    const timer = window.setInterval(async () => {
      try {
        const response = await fetch(`${API_BASE}/jobs/${jobId}`)
        if (!response.ok || !active) return
        const job = await response.json() as { status: string; error?: string }
        if (!active) return
        if (job.status === 'failed' || job.status === 'cancelled' || job.status === 'done') {
          setPending(false)
          setJobId(null)
          setMessage(job.status === 'done' ? 'Auswahl gerendert.' : job.error || 'Renderauftrag abgebrochen.')
          if (job.status === 'done') setRanges([])
        }
      } catch { /* the engine may be restarting */ }
    }, 2000)
    return () => { active = false; window.clearInterval(timer) }
  }, [jobId])

  const moveVideo = (time: number, play: boolean): void => {
    const el = video.current
    if (!el || el.readyState < 1) return
    el.currentTime = Math.max(0, Math.min(el.duration, time - (block?.start ?? 0)))
    el.playbackRate = speed
    destination.current = null
    if (play) void el.play().catch(() => undefined)
  }

  const seek = (time: number, play = false): void => {
    if (!info) return
    const t = Math.max(0, Math.min(info.duration, time))
    const next = info.blocks?.find(b => b.start <= t && t < b.end)
      ?? info.blocks?.find(b => Math.abs(b.end - t) < .01)
    if (info.blocks && !next) {
      setMessage('An dieser Stelle fehlt ein Aufnahmeblock.')
      return
    }
    setMessage('')
    setCursor(t)
    reveal(t)
    destination.current = { time: t, play }
    if (next?.index !== block?.index) setBlock(next)
    else moveVideo(t, play)
  }

  const setPoint = (set: (value: number) => void): void => {
    const el = video.current
    el?.pause()
    const position = el && el.readyState >= 1 ? el.currentTime + (block?.start ?? 0) : cursor
    set(Math.round(position * 100) / 100)
  }
  const valid = markIn !== null && markOut !== null && markOut - markIn + 1e-8 >= .25
  const locked = busy || pending
  const addRange = (): void => {
    if (!valid || locked || ranges.length >= 64) return
    setRanges(list => [...list, [markIn, markOut] as SourceRange].sort((a, b) => a[0] - b[0]))
    setMarkIn(null)
    setMarkOut(null)
  }

  const submit = async (): Promise<void> => {
    if (locked || !ranges.length) return
    video.current?.pause()
    setPending(true)
    setMessage('')
    try {
      setJobId(await onExpand(ranges))
      setMessage('Die ausgewählten Bereiche werden mit dem Clip gerendert.')
    } catch (error) {
      setMessage(String(error))
      setPending(false)
    }
  }

  const band = (a: number, b: number, color: string): JSX.Element | null => {
    const lo = Math.max(a,from)
    const hi = Math.min(b,to)
    if (hi <= lo || !span) return null
    return <span aria-hidden className={`absolute inset-y-0 rounded-sm ${color}`}
      style={{ left: `${100*(lo-from)/span}%`, width: `${100*(hi-lo)/span}%` }} />
  }

  return <section data-original-context tabIndex={0} className="border border-raised/60 rounded-lg p-3 space-y-3"
    onKeyDown={event => {
      if (!open || !info || locked || event.ctrlKey || event.metaKey || event.altKey ||
          (event.target as HTMLElement).closest('input, select, textarea')) return
      if (event.key.toLowerCase() === 'i') { event.preventDefault(); setPoint(setMarkIn) }
      if (event.key.toLowerCase() === 'o') { event.preventDefault(); setPoint(setMarkOut) }
    }}>
    <button type="button" className="btn-ghost !py-1.5" disabled={busy} aria-expanded={open}
      onClick={() => setOpen(value => !value)}>{open ? '▾' : '▸'} Originalkontext</button>
    {open && <>
      {info ? <>
        <video ref={video} className="w-full max-h-80 bg-base rounded-lg" controls preload="metadata"
          src={`${api}/media${block ? `?block=${block.index}` : ''}`}
          onLoadedMetadata={() => {
            const target = destination.current ?? { time: cursor, play: false }
            moveVideo(target.time, target.play)
          }}
          onTimeUpdate={() => {
            const el = video.current
            if (!el || destination.current) return
            const time = Math.min(block?.end ?? info.duration, el.currentTime + (block?.start ?? 0))
            setCursor(time)
            if (!el.paused && (time < from || time > to)) reveal(time)
            if (previewEnd.current !== null && time >= previewEnd.current) {
              el.pause()
              previewEnd.current = null
            }
          }}
          onEnded={() => {
            const next = block && info.blocks?.find(b => b.index > block.index && Math.abs(b.start - block.end) < .08)
            if (next && (previewEnd.current === null || next.start < previewEnd.current)) seek(next.start, true)
          }}
          onError={() => setMessage('Dieser Teil des Originals konnte nicht abgespielt werden.')} />
        <div className="flex flex-wrap items-center gap-2 text-sm" role="group" aria-label="Zoom im Originalkontext">
          <button type="button" className="btn-ghost" aria-label="Zeitstrahl herauszoomen" disabled={!zoomed}
            onClick={()=>zoomAt(2,cursor)}>−</button>
          <button type="button" className="btn-ghost" aria-label="Zeitstrahl hineinzoomen" disabled={span<=Math.min(2,duration)}
            onClick={()=>zoomAt(.5,cursor)}>+</button>
          <button type="button" className="btn-ghost" disabled={!zoomed} onClick={()=>setViewport(null)}>Ganzes Video</button>
          <span className="text-xs text-muted">Strg + Mausrad zum Zoomen</span>
        </div>
        <div ref={timeline} className="relative">
          <div className="absolute inset-x-0 top-1/2 h-3 -translate-y-1/2 rounded bg-raised pointer-events-none">
            {info.blocks?.map(b => <span key={b.index}>{band(b.start, b.end, 'bg-muted/25')}</span>)}
            {band(info.start, info.end, 'bg-accent')}
            {ranges.map(([a, b], i) => <span key={i}>{band(a, b, 'bg-amber-400')}</span>)}
            {valid && band(markIn, markOut, 'bg-amber-200/70')}
          </div>
          <input type="range" min={from} max={to} step={.01} value={Math.max(from,Math.min(to,cursor))} aria-label="Position im Original"
            aria-valuetext={timecode(cursor)}
            className={`relative z-10 block h-8 w-full appearance-none bg-transparent accent-white [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:h-6 [&::-webkit-slider-thumb]:w-1.5 [&::-webkit-slider-thumb]:rounded ${cursor < from || cursor > to ? '[&::-webkit-slider-thumb]:bg-transparent' : '[&::-webkit-slider-thumb]:bg-white'}`}
            onChange={event => { previewEnd.current = null; seek(event.target.valueAsNumber) }} />
        </div>
        {zoomed && <>
          <div className="flex justify-between font-mono text-xs text-muted">
            {[from,from+span/2,to].map((time,i)=><span key={i}>{timecode(time)}</span>)}
          </div>
          <label className="flex items-center gap-3 text-xs text-muted">
            Sichtfenster verschieben
            <input type="range" className="min-w-0 flex-1 accent-accent" min={0} max={duration-span} step="any"
              value={from} onChange={event=>setViewport({start:event.target.valueAsNumber,span})} />
          </label>
        </>}
        <div className="flex flex-wrap justify-between gap-2 text-xs text-muted">
          <span className="font-mono text-ink">{timecode(cursor)} / {timecode(info.duration)}</span>
          <span>Türkis: aktueller Clip · Gelb: Auswahl</span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <button type="button" className="btn-ghost" onClick={() => { previewEnd.current = null; seek(info.start) }}>Clip-Start</button>
          <button type="button" className="btn-ghost" onClick={() => { previewEnd.current = null; seek(info.end) }}>Clip-Ende</button>
          <label>Sichtung <select className="input !w-auto !py-1" value={speed}
            onChange={event => setSpeed(Number(event.target.value))}>
            {[1, 1.5, 2, 3, 4].map(rate => <option key={rate} value={rate}>{rate}×</option>)}
          </select></label>
          {info.blocks && <button type="button" className="btn-ghost" disabled={locked}
            onClick={() => { video.current?.pause(); setInfo(null); setReload(v => v + 1) }}>Aufnahme aktualisieren</button>}
        </div>
        <div className="flex flex-wrap items-end gap-3 border-t border-raised/60 pt-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <button type="button" className="btn-ghost" disabled={locked} onClick={() => setPoint(setMarkIn)}>In setzen (I)</button>
            <label>In (s) <input aria-label="In-Punkt in Sekunden" className="input !w-24" type="number" min={0} max={info.duration}
              step={.01} disabled={locked} value={markIn ?? ''} placeholder="–"
              onChange={e => setMarkIn(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : null)} /></label>
            <button type="button" className="btn-ghost" disabled={locked} onClick={() => setPoint(setMarkOut)}>Out setzen (O)</button>
            <label>Out (s) <input aria-label="Out-Punkt in Sekunden" className="input !w-24" type="number" min={0} max={info.duration}
              step={.01} disabled={locked} value={markOut ?? ''} placeholder="–"
              onChange={e => setMarkOut(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : null)} /></label>
          </div>
          <button type="button" className="btn-ghost" disabled={!valid || markIn < 0 || markOut > info.duration || locked || ranges.length >= 64}
            onClick={addRange}>Bereich hinzufügen</button>
        </div>
        {ranges.length > 0 && <ul aria-label="Ausgewählte Schnittbereiche" className="divide-y divide-raised rounded border border-raised/60">
          {ranges.map(([a, b], i) => <li key={i} className="flex flex-wrap items-center gap-3 px-2 py-1 text-sm">
            <button type="button" className="font-mono text-amber-300 hover:underline"
              onClick={() => { previewEnd.current = null; seek(a) }}>{timecode(a)} – {timecode(b)}</button>
            <span className="text-muted">{(b - a).toFixed(2)} s</span>
            <button type="button" className="btn-ghost ml-auto" onClick={() => { previewEnd.current = b; seek(a, true) }}>Abspielen</button>
            <button type="button" className="btn-ghost" disabled={locked}
              onClick={() => setRanges(list => list.filter((_, n) => n !== i))}>Entfernen</button>
          </li>)}
        </ul>}
        <button type="button" className="btn-accent w-full" disabled={locked || ranges.length === 0} onClick={() => void submit()}>
          {ranges.length === 0 ? 'Auswahl in den Clip übernehmen' : ranges.length === 1
            ? '1 Bereich in den Clip übernehmen' : `${ranges.length} Bereiche in den Clip übernehmen`}
        </button>
      </> : !message && <p className="text-sm text-muted">Original wird geladen …</p>}
      {message && <p role="status" className="text-sm text-muted break-words">{message}</p>}
      {!info && message && <button type="button" className="btn-ghost" onClick={() => setReload(v => v + 1)}>Erneut laden</button>}
    </>}
  </section>
}
