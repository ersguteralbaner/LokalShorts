import { useEffect, useRef, useState } from 'react'
import type { LiveOverlay } from '../lib/types'
import { API_BASE } from '../lib/api'
import { bakedToOrig } from './TimelineEditor'

const clampHookWidth = (width: number): number => Math.max(.35, Math.min(.98, Math.round(width * 100) / 100))

/** Live DOM rendition of PENDING burned-in text — the hook title and
 *  restyled/corrected captions — drawn over the editor video in the same
 *  place and proportions the render will burn them (ASS styles are
 *  calibrated on a 1920-tall canvas; everything here scales by
 *  boxHeight/1920, which holds for portrait and landscape alike).
 *  Shown only while those changes are pending, so users see caption style,
 *  text fixes, censoring and hooks instantly instead of waiting for the
 *  ~1 minute Update-preview render. */
export default function LiveTextOverlay({
  videoRef,
  overlay,
  onHookMove,
  onHookResize,
  onCaptionMove
}: {
  videoRef: React.RefObject<HTMLVideoElement>
  overlay: LiveOverlay | null
  onHookMove?: (x: number, y: number) => void
  onHookResize?: (width: number) => void
  onCaptionMove?: (x: number, y: number) => void
}): JSX.Element | null {
  const boxRef = useRef<HTMLDivElement>(null)
  const dragOffset = useRef({ x: 0, y: 0 })
  const widthDrag = useRef<{ x: number; width: number; scale: number } | null>(null)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const [t, setT] = useState(0) // playhead in original-clip seconds
  const [laidOut, setLaidOut] = useState<{ request: string; lines: string[]; width: number }>()
  const hook = overlay?.hook
  const layoutRequest = hook?.text && (hook.background === 'rounded' || hook.max_width !== undefined) ?
    JSON.stringify({
      landscape: box.w > box.h,
      hook: {
        text: hook.text, font: hook.font, font_size: hook.font_size, bold: hook.bold, italic: hook.italic,
        background: hook.background, background_padding: hook.background_padding,
        max_width: hook.max_width, outline: hook.outline
      }
    }) : ''

  useEffect(() => {
    if (!layoutRequest) return
    const request = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const reply = await fetch(`${API_BASE}/hooks/layout`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: layoutRequest, signal: request.signal
        })
        if (!reply.ok) return
        const layout = await reply.json() as { lines: string[]; width: number }
        if (!request.signal.aborted) setLaidOut({ request: layoutRequest, ...layout })
      } catch {
        // The live CSS preview still responds while the server is unavailable.
      }
    }, 80)
    return () => { window.clearTimeout(timer); request.abort() }
  }, [layoutRequest])

  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setBox({ w: el.clientWidth, h: el.clientHeight }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [overlay === null])

  // Follow playback on rAF (timeupdate is too coarse for 1-3 word captions).
  const bakedKeep = overlay?.bakedKeep
  useEffect(() => {
    if (!overlay) return
    let raf = 0
    const tick = (): void => {
      raf = requestAnimationFrame(tick)
      const el = videoRef.current
      if (!el) return
      const tOrig = bakedToOrig(el.currentTime, bakedKeep)
      setT((prev) => (Math.abs(prev - tOrig) > 0.02 ? tOrig : prev))
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [videoRef, bakedKeep, overlay === null])

  if (!overlay || (!overlay.hook && !overlay.captions && !overlay.burnedHook)) return null

  const s = box.h / 1920 // ASS values are calibrated at a 1920-tall canvas

  // The hook burns at 0..seconds of the FINAL cut — convert the original-
  // timeline playhead to elapsed kept-time under the current edit.
  const elapsed = overlay.keep.reduce((acc, [a, b]) => acc + Math.max(0, Math.min(t, b) - a), 0) / (overlay.speed ?? 1)
  const showHook = overlay.hook && overlay.hook.text &&
    (overlay.hookCtaStart === undefined || elapsed < overlay.hookCtaStart) &&
    (overlay.hookEditing || elapsed <= overlay.hook.seconds)

  const line = overlay.captions?.lines.find((l) => t >= l.start && t <= l.end)
  const st = overlay.captions?.style
  // The other speaker's line, in their colour (lib/speakerTurns.ts marks it).
  const lineColor = st && line?.speaker && st.second_speaker ? st.second_speaker_color : st?.color
  const capSize = st ? Math.max(40, Math.min(140, st.font_size)) * s : 0
  const capPos: React.CSSProperties =
    st?.position === 'custom'
      ? { left: `${st.x * 100}%`, top: `${st.y * 100}%`, transform: 'translate(-50%, -50%)' }
      : st?.position === 'top'
      ? { top: 140 * s }
      : st?.position === 'middle'
        ? { top: '50%', transform: 'translateY(-50%)' }
        : { bottom: 440 * s }

  // Frosted strip over text that's ALREADY burned into the preview file, so
  // the old caption/hook doesn't ghost through behind the pending one.
  const burnedLine = overlay.burned?.lines.find((l) => t >= l.start && t <= l.end)
  const maskBand = (position: string, fontSizeAss: number, marginAss: number): JSX.Element => {
    const size = Math.max(40, Math.min(140, fontSizeAss)) * s
    const band: React.CSSProperties =
      position === 'top'
        ? { top: Math.max(0, marginAss * s - size * 0.35), height: size * 3 }
        : position === 'middle'
          ? { top: '50%', transform: 'translateY(-50%)', height: size * 3 }
          : { bottom: Math.max(0, marginAss * s - size * 0.35), height: size * 3 }
    return (
      <div
        className="absolute inset-x-0"
        style={{
          ...band,
          margin: `0 ${30 * s}px`,
          borderRadius: 10 * s,
          backdropFilter: 'blur(16px)',
          background: 'rgba(0,0,0,0.35)'
        }}
      />
    )
  }

  const moveCaption = (e: React.PointerEvent<HTMLParagraphElement>): void => {
    const r = boxRef.current?.getBoundingClientRect()
    if (!r || !r.width || !r.height || !onCaptionMove) return
    const item = e.currentTarget.getBoundingClientRect()
    const mx = Math.max(.03, Math.min(.49, item.width / (2 * r.width)))
    const my = Math.max(.03, Math.min(.49, item.height / (2 * r.height)))
    onCaptionMove(Math.max(mx, Math.min(1-mx,(e.clientX-r.left-dragOffset.current.x)/r.width)), Math.max(my, Math.min(1-my,(e.clientY-r.top-dragOffset.current.y)/r.height)))
  }
  const outline = (px: number): React.CSSProperties => ({
    WebkitTextStroke: `${Math.max(1, px)}px black`,
    textShadow: `0 ${Math.max(1, 2 * s)}px ${Math.max(2, 5 * s)}px rgba(0,0,0,0.85)`
  })

  return (
    <div ref={boxRef} className="absolute inset-0 z-10 pointer-events-none overflow-hidden">
      {/* masks go first so pending text draws on top of them */}
      {burnedLine && overlay.burned?.style.position === 'custom' && (
        <div className="absolute" style={{left:`${overlay.burned.style.x*100}%`,top:`${overlay.burned.style.y*100}%`,transform:'translate(-50%,-50%)',width:'90%',height:overlay.burned.style.font_size*s*2.7,backdropFilter:'blur(16px)',background:'rgba(0,0,0,.25)'}} />
      )}
      {burnedLine &&
        overlay.burned && overlay.burned.style.position !== 'custom' &&
        maskBand(
          overlay.burned.style.position,
          overlay.burned.style.font_size,
          overlay.burned.style.position === 'top' ? 140 : 440
        )}
      {overlay.burnedHook && elapsed <= overlay.burnedHook.seconds && (
        overlay.burnedHook.x === undefined ? maskBand('top', 96, 190) :
          <div className="absolute" style={{left:`${overlay.burnedHook.x*100}%`,top:`${(overlay.burnedHook.y ?? .13)*100}%`,transform:'translate(-50%,-50%)',width:'75%',height:Math.max(40,(overlay.burnedHook.font_size ?? 96)*s*2.7),backdropFilter:'blur(16px)',background:'rgba(0,0,0,.25)'}} />
      )}
      {showHook && overlay.hook && (() => {
        const h = overlay.hook
        const align = h.align ?? 'center'
        const rounded = h.background === 'rounded'
        const bg = h.background === 'box' || rounded
        const anchor = align === 'left' ? 0 : align === 'right' ? 1 : .5
        const measured = laidOut?.request === layoutRequest ? laidOut : undefined
        const limit = h.max_width ?? .88
        const width = measured?.width
        const x = width === undefined ? h.x ?? .5 :
          Math.max(anchor * width, Math.min(1 - (1 - anchor) * width, h.x ?? .5))
        const move = (e: React.PointerEvent<HTMLDivElement>): void => {
          const rect = boxRef.current?.getBoundingClientRect()
          if (!rect || !onHookMove) return
          onHookMove(Math.max(.03,Math.min(.97,(e.clientX-rect.left)/rect.width)),Math.max(.03,Math.min(.97,(e.clientY-rect.top)/rect.height)))
        }
        const handle = (side: 'left' | 'right'): JSX.Element => {
          const direction = side === 'right' ? 1 : -1
          return <span
            data-hook-resize
            role="slider"
            tabIndex={0}
            aria-label={side === 'left' ? 'Linker Griff für die Hook-Breite' : 'Rechter Griff für die Hook-Breite'}
            aria-valuemin={35}
            aria-valuemax={98}
            aria-valuenow={Math.round(limit * 100)}
            title="Ziehen, um die Hook-Breite zu ändern"
            className={`absolute top-1/2 z-10 h-8 w-5 -translate-y-1/2 rounded focus-visible:ring-2 focus-visible:ring-sky-300 ${side === 'left' ? '-left-2' : '-right-2'}`}
            style={{ cursor: 'ew-resize', touchAction: 'none' }}
            onPointerDown={e => {
              const rect = boxRef.current?.getBoundingClientRect()
              if (!rect?.width || !onHookResize) return
              e.stopPropagation()
              e.preventDefault()
              e.currentTarget.setPointerCapture(e.pointerId)
              widthDrag.current = { x: e.clientX, width: limit, scale: direction * (align === 'center' ? 2 : 1) / rect.width }
            }}
            onPointerMove={e => {
              e.stopPropagation()
              const drag = widthDrag.current
              if (drag && e.currentTarget.hasPointerCapture(e.pointerId)) {
                onHookResize?.(clampHookWidth(drag.width + (e.clientX - drag.x) * drag.scale))
              }
            }}
            onLostPointerCapture={() => { widthDrag.current = null }}
            onKeyDown={e => {
              if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
              e.preventDefault()
              onHookResize?.(clampHookWidth(limit + (e.key === 'ArrowRight' ? .01 : -.01)))
            }}
          >
            <span className="absolute inset-y-1 left-1/2 w-1 -translate-x-1/2 rounded-full bg-sky-300 shadow-[0_0_2px_#000]" />
          </span>
        }
        return <div
          className="absolute leading-tight"
          onPointerDown={e=>{ if (!overlay.hookEditing) return; e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId); move(e) }}
          onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId)) move(e)}}
          style={{left:`${x*100}%`, top:h.y === undefined ? 190*s : `${h.y*100}%`, transform:`translate(${-100*anchor}%,${h.y === undefined?'0%':'-50%'})`,
            maxWidth:`${Math.max(limit, width ?? 0)*100}%`,width:width === undefined ? 'fit-content' : `${width*100}%`,
            whiteSpace:measured ? 'pre' : 'pre-wrap',overflowWrap:'break-word',textAlign:align,boxSizing:'border-box',lineHeight:rounded&&h.max_width!==undefined?1.15:undefined,
            fontFamily:h.font ?? 'Arial Black',fontWeight:(h.bold ?? true)?(h.font==='Arial'?700:900):400,fontStyle:h.italic?'italic':'normal',fontSize:(h.font_size ?? 96)*s,color:h.color ?? '#FFFFFF',
            WebkitTextStroke:bg?'0px':`${(h.outline ?? 9)*s/2}px ${h.outline_color ?? '#000000'}`,
            textShadow:!bg && (h.shadow ?? true)?`0 ${3*s}px ${5*s}px #000`:'none',
            pointerEvents:overlay.hookEditing?'auto':'none',cursor:overlay.hookEditing?'move':'default',touchAction:'none',zIndex:12,
            outline:overlay.hookEditing?'1px dashed #38bdf8':undefined}}>
          <span style={{display:'inline',padding:bg?`${(rounded?(h.background_padding??22):8)*s}px`:0,borderRadius:rounded?(h.background_radius??18)*s:0,background:bg?`${h.background_color ?? '#000000'}${Math.round((h.background_opacity ?? .85)*255).toString(16).padStart(2,'0')}`:undefined,boxDecorationBreak:rounded?'clone':undefined,WebkitBoxDecorationBreak:rounded?'clone':undefined}}>{measured ? measured.lines.join('\n') : h.text}</span>
          {overlay.hookEditing && onHookResize && align !== 'left' && handle('left')}
          {overlay.hookEditing && onHookResize && align !== 'right' && handle('right')}
        </div>
      })()}
      {(line || overlay.captionEditing) && st && (
        <p
          className="absolute text-center leading-snug"
          onPointerDown={e=>{ if (!overlay.captionEditing) return; e.preventDefault(); const r=e.currentTarget.getBoundingClientRect(); dragOffset.current={x:e.clientX-r.left-r.width/2,y:e.clientY-r.top-r.height/2}; e.currentTarget.setPointerCapture(e.pointerId); }}
          onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId)) moveCaption(e)}}
          style={{
            ...capPos,
            ...(st.position !== 'custom' ? { left: '50%', transform: st.position === 'middle' ? 'translate(-50%, -50%)' : 'translateX(-50%)' } : {}),
            width:'max-content', maxWidth:'94%', margin:0,
            pointerEvents:overlay.captionEditing?'auto':'none', cursor:overlay.captionEditing?'move':'default', touchAction:'none',
            outline:overlay.captionEditing?'1px dashed #38bdf8':undefined,
            fontFamily: st.font,
            fontSize: `${capSize}px`,
            fontWeight: 700,
            color: lineColor ?? st.color,
            padding: `0 ${60 * s}px`,
            ...outline(3.5 * s),
            ...(overlay.captionHitTargetOnly && line ? { color:'transparent', WebkitTextStroke:'0px', textShadow:'none' } : {})
          }}
        >
          {!line ? (st.uppercase ? 'CAPTION VERSCHIEBEN' : 'Caption verschieben') : st.highlight ? (
            // Which word is being said right now. The burn uses Whisper's
            // real word timings; the preview has only the line's span, so it
            // splits it by word length — the same fallback the burn uses for
            // hand-edited text.
            (() => {
              const words = line.text.split(/\s+/).filter(Boolean)
              const weights = words.map((w) => Math.max(1, w.length))
              const total = weights.reduce((a, b) => a + b, 0)
              const span = Math.max(0.05, line.end - line.start)
              let acc = line.start
              const bounds = weights.map((wgt) => {
                const a = acc
                acc += (span * wgt) / total
                return a
              })
              let hot = -1
              bounds.forEach((b, i) => {
                if (t >= b) hot = i
              })
              return words.map((w, i) => (
                <span key={i} style={{ color: overlay.captionHitTargetOnly ? 'transparent' : i === hot ? st.highlight_color : lineColor }}>
                  {(st.uppercase ? w.toUpperCase() : w) + (i < words.length - 1 ? ' ' : '')}
                </span>
              ))
            })()
          ) : st.uppercase ? (
            line.text.toUpperCase()
          ) : (
            line.text
          )}
        </p>
      )}
      {overlay.captions && (
        <span className="absolute top-2 right-2 bg-black/60 text-white/80 text-[10px] px-1.5 py-0.5 rounded">
          caption preview — Apply burns it in
        </span>
      )}
    </div>
  )
}
