import { useEffect, useState } from 'react'
import { API_BASE } from '../lib/api'
import ClipDurationFields from '../components/queue/ClipDurationFields'

type RecordingBlock = {index:number;start:number;end:number;raw_bytes:number;source_bytes:number;imported:boolean}
const gb = (bytes:number):string => (bytes/1024**3).toFixed(2)+" GB"
type Session = { id:string; channel:string; platform:string; started:string; status:string; error:string; blocks:number; queued:number; interval_minutes:number; min_clip_seconds?:number; max_clip_seconds?:number|null; chat_status?:string;recording_blocks?:RecordingBlock[] }
type Profile = {id:string;url:string;enabled:boolean;status:string;mode:string;transcript_only:boolean;minimum_hourly:number;interval_minutes:number;min_clip_seconds:number;max_clip_seconds?:number|null;last_check?:string|null;retry_in?:number|null}
type TwitchState = {connected:boolean;login:string;client_id:string;message:string;pending:{code:string;url:string;expires_in:number}|null}
type State = { sessions:Session[]; profiles:Profile[]; twitch:TwitchState; error:string; youtube_captions:boolean }
async function call<T>(path:string, body?:unknown):Promise<T> {
  const res=await fetch(`${API_BASE}/localshorts${path}`,body===undefined?undefined:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
  if(!res.ok) throw new Error(await res.text()); return res.json() as Promise<T>
}
export function YoutubeCaptionPreference(): JSX.Element {
  const [enabled,setEnabled]=useState<boolean|null>(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  useEffect(()=>{let gone=false;call<State>('/live').then(v=>{if(!gone)setEnabled(v.youtube_captions)}).catch(e=>{if(!gone)setError(String(e))});return()=>{gone=true}},[])
  return <div className="card space-y-3">
    <h3 className="font-semibold">YouTube-Transkripte</h3>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={enabled===true} disabled={enabled===null||busy} onChange={async e=>{
      const next=e.target.checked;setBusy(true);setError('');try{const r=await call<{youtube_captions:boolean}>('/preferences',{youtube_captions:next});setEnabled(r.youtube_captions)}catch(err){setError(String(err))}finally{setBusy(false)}
    }}/> Vorhandene YouTube-Untertitel bevorzugen</label>
    <p className="text-xs text-muted">Originalsprache, manuell vor automatisch. Ohne passende Untertitel bleibt Whisper unverändert. Bereits gespeicherte Transkripte werden wie bisher wiederverwendet.</p>
    {error&&<p className="text-xs text-muted">{error}</p>}
  </div>
}
function validLength(minimum:number, maximum:number):boolean {
  return Number.isInteger(minimum) && Number.isInteger(maximum)
    && minimum >= 10 && maximum <= 180 && minimum <= maximum
}

export default function LocalShortsLive():JSX.Element {
  const [url,setUrl]=useState('');const [quality,setQuality]=useState('best');const [mode,setMode]=useState('auto')
  const [captions,setCaptions]=useState(true);const [autoStart,setAutoStart]=useState(true)
  const [transcriptOnly,setTranscriptOnly]=useState(false);const [minimum,setMinimum]=useState(1);const [clientId,setClientId]=useState('')
  const [minSeconds,setMinSeconds]=useState<number | undefined>(60)
  const [maxSeconds,setMaxSeconds]=useState<number | undefined>(90)
  const [profileLengths,setProfileLengths]=useState<Record<string,{min?:number;max?:number}>>({})
  const [interval,setIntervalMinutes]=useState(20);const [profileIntervals,setProfileIntervals]=useState<Record<string,number>>({})
  const [state,setState]=useState<State|null>(null);const [error,setError]=useState('');const [busy,setBusy]=useState(false)
  useEffect(()=>{let gone=false;const refresh=()=>call<State>('/live').then(v=>{if(!gone)setState(v)}).catch(e=>{if(!gone)setError(String(e))});void refresh();const timer=window.setInterval(refresh,3000);return()=>{gone=true;window.clearInterval(timer)}},[])
  const action=async(path:string,body:unknown,clear=false):Promise<void>=>{setBusy(true);setError('');try{await call(path,body);if(clear)setUrl('');setState(await call<State>('/live'))}catch(e){setError(String(e))}finally{setBusy(false)}}
  const options={url:url.trim(),quality,mode,captions,auto_start:autoStart,transcript_only:transcriptOnly,minimum_hourly:minimum,interval_minutes:interval,min_clip_seconds:minSeconds,max_clip_seconds:maxSeconds}
  return <div className="p-6 space-y-5 overflow-y-auto h-full">
    <h2 className="text-2xl font-bold">Live-Aufnahmen</h2>
    <div className="card space-y-3">
      <p className="text-sm text-muted">Twitch und YouTube parallel aufnehmen. Nach jedem abgeschlossenen Aufnahmeblock wird genau ein normaler Kitty-Auftrag erstellt. Kein überlappendes Analysefenster.</p>
      <input className="input" placeholder="https://www.twitch.tv/kanal oder https://www.youtube.com/@kanal/live" value={url} onChange={e=>setUrl(e.target.value)} />
      <div className="flex flex-wrap gap-3 items-center">
        <label className="text-sm">Qualität <select className="input !w-auto" value={quality} onChange={e=>setQuality(e.target.value)}><option value="best">Beste verfügbare</option><option value="1080p,720p,best">1080p bevorzugt</option><option value="720p,best">720p bevorzugt</option><option value="480p,best">480p bevorzugt</option></select></label>
        <label className="text-sm">Layout <select className="input !w-auto" value={mode} onChange={e=>setMode(e.target.value)}><option value="auto">Auto (AI)</option><option value="podcast">Podcast</option><option value="gaming">Gaming / Reaction</option><option value="vertical_live">Vertical Live</option></select></label>
        <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={captions} onChange={e=>setCaptions(e.target.checked)}/> Captions</label>
      </div>
      <div className="flex gap-4 flex-wrap items-center">
        <label className="text-sm">Analyse <select className="input !w-auto" value={transcriptOnly?'text':'multi'} onChange={e=>setTranscriptOnly(e.target.value==='text')}><option value="multi">Multimodal (Kitty)</option><option value="text">Nur Transkript</option></select></label>
        <label className="text-sm">Mindestanzahl Clips/Abschnitt <input className="input !w-20" type="number" min="0" max="10" value={minimum} onChange={e=>setMinimum(Math.max(0,Math.min(10,Math.floor(Number(e.target.value)||0))))}/></label>
      </div>
      <div className="flex flex-wrap gap-3 items-center">
        <ClipDurationFields minimum={minSeconds} maximum={maxSeconds}
          onMinimum={setMinSeconds} onMaximum={setMaxSeconds} />
        <button className="btn-ghost" onClick={()=>{setMinSeconds(61);setMaxSeconds(180)}}>61–180 s (60s+)</button>
      </div>
      <div className="space-y-2 max-w-xl">
        <label htmlFor="live-interval" className="text-sm font-medium">Analyseintervall: {interval} Minuten</label>
        <input id="live-interval" className="w-full accent-[#38BDF8]" type="range" min={5} max={120} step={5} value={interval} onChange={e=>setIntervalMinutes(Number(e.target.value))}/>
        <div className="flex justify-between text-xs text-muted"><span>5 min</span><span>60 min</span><span>120 min</span></div>
        <p className="text-xs text-muted">Pro abgeschlossenem Abschnitt eine Analyse. Kürzere Intervalle erzeugen mehr Warteschlangenaufträge, nicht mehr parallele GPU-Durchläufe.</p>
      </div>
      <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={autoStart} onChange={e=>setAutoStart(e.target.checked)}/> Abschnittsauftrag automatisch starten, wenn keine anderen Aufträge warten</label>
      <button className="btn-accent" disabled={busy||!url.trim()||minSeconds===undefined||maxSeconds===undefined||!validLength(minSeconds,maxSeconds)} onClick={()=>void action('/live',options,true)}>Aufnahme starten</button>
      <button className="btn-ghost ml-2" disabled={busy||!url.trim()||minSeconds===undefined||maxSeconds===undefined||!validLength(minSeconds,maxSeconds)} onClick={()=>void action('/watch',options,true)}>Kanal automatisch überwachen</button>
      <button className="btn-ghost ml-2" onClick={()=>window.dispatchEvent(new Event('open-queue'))}>Warteschlange öffnen</button>
      <p className="text-xs text-muted">Die originale Kitty-Warteschlange kann pausiert werden. Unvollständige Abschnitte werden nicht automatisch analysiert. Aufnahmen und Quelldateien bleiben gespeichert. Die App muss laufen.</p>
    </div>
    {(error||state?.error)&&<p role="status" className="text-sm text-muted">{error||state?.error}</p>}
    <div className="card space-y-2">
      <h3 className="font-semibold">Twitch Live-Chat</h3>
      <p className="text-xs text-muted">{state?.twitch.connected?`Verbunden: ${state.twitch.login}`:'Optional verbinden, damit Chat-Spitzen zur Aufnahme gespeichert werden.'} {state?.twitch.message}</p>
      {state?.twitch.pending ? <div className="space-y-2"><p>Code: <strong>{state.twitch.pending.code}</strong></p><button className="btn-accent" onClick={()=>void window.studio.openExternal(state.twitch.pending!.url)}>Twitch-Freigabe öffnen</button><button className="btn-ghost" disabled={busy} onClick={()=>void action('/twitch',{action:'cancel'})}>Abbrechen</button></div> : state?.twitch.connected ? <button className="btn-ghost" disabled={busy} onClick={()=>void action('/twitch',{action:'disconnect'})}>Trennen</button> : <div className="flex gap-2"><input className="input" placeholder={state?.twitch.client_id||'Öffentliche Twitch-Client-ID'} value={clientId} onChange={e=>setClientId(e.target.value)}/><button className="btn-accent" disabled={busy||!(clientId||state?.twitch.client_id)} onClick={()=>void action('/twitch',{client_id:clientId||state?.twitch.client_id})}>Verbinden</button></div>}
      <p className="text-xs text-muted">Nur anonyme Aktivitätszahlen; keine zusätzliche Analyse bei Chat-Spitzen. Anmeldedaten bleiben auf dem Server.</p>
    </div>
    <div className="card space-y-3">
      <h3 className="font-semibold">Gespeicherte Live-Kanäle</h3>
      {state?.profiles.map(p=>{
        const draft = profileLengths[p.id] ?? {min:p.min_clip_seconds,max:p.max_clip_seconds ?? undefined}
        const minutes = profileIntervals[p.id] ?? p.interval_minutes
        const dirty = minutes!==p.interval_minutes || draft.min!==p.min_clip_seconds
          || draft.max!==(p.max_clip_seconds ?? undefined)
        const valid = draft.min!==undefined && validLength(draft.min,draft.max ?? 180)
        return <div key={p.id} className="flex gap-2 flex-wrap items-center border-t border-raised/60 pt-2">
          <div className="flex-1 space-y-2">
            <p className="text-sm">{p.url}</p>
            <p className="text-xs text-muted">{p.status} · {p.mode} · {p.transcript_only?'Nur Transkript':'Multimodal'} · Min. {p.minimum_hourly}/Abschnitt</p>
            <p className="text-xs text-muted">{p.last_check ? `Letzte Prüfung: ${new Date(p.last_check).toLocaleTimeString()}` : "Noch nicht geprüft"}{p.retry_in!=null ? ` · Nächster Versuch in ${p.retry_in}s` : ""}</p>
            <label className="text-xs">Intervall: {minutes} min <input aria-label="Analyseintervall des Kanals" className="accent-[#38BDF8]" type="range" min={5} max={120} step={5} value={minutes} onChange={e=>setProfileIntervals(old=>({...old,[p.id]:Number(e.target.value)}))}/></label>
            <ClipDurationFields minimum={draft.min} maximum={draft.max}
              onMinimum={min=>setProfileLengths(old=>({...old,[p.id]:{...draft,min}}))}
              onMaximum={max=>setProfileLengths(old=>({...old,[p.id]:{...draft,max}}))} />
            <button className="btn-ghost" disabled={busy||!dirty||!valid} onClick={()=>void action(`/watch/${p.id}`,{interval_minutes:minutes,min_clip_seconds:draft.min,max_clip_seconds:draft.max ?? null})}>Speichern</button>
            <span className="text-xs text-muted">Ab nächstem Aufnahmestart</span>
          </div>
          <button className="btn-ghost" disabled={busy||!p.enabled||p.retry_in==null} onClick={()=>void action(`/watch/${p.id}`,{check_now:true})}>Jetzt prüfen</button>
          <button className="btn-ghost" disabled={busy} onClick={()=>void action(`/watch/${p.id}`,{enabled:!p.enabled})}>{p.enabled?'Pausieren':'Fortsetzen'}</button>
          <button className="btn-ghost" disabled={busy} onClick={()=>{if(window.confirm('Monitoring-Profil entfernen? Aufnahmen bleiben erhalten.'))void action(`/watch/${p.id}`,{remove:true})}}>Entfernen</button>
        </div>
      })}
      {state?.profiles.length===0&&<p className="text-xs text-muted">Keine gespeicherten Live-Kanäle.</p>}
    </div>
    <h3 className="font-semibold">Aufnahmen</h3>
    <div className="space-y-3">{state?.sessions.map(s=><div key={s.id} className="card flex flex-wrap items-center gap-3"><div className="flex-1 min-w-0"><p className="font-semibold">{s.channel} · {s.platform}</p><p className="text-xs text-muted">{s.started} · {s.status} · {s.min_clip_seconds?`${s.max_clip_seconds ? `${s.min_clip_seconds}–${s.max_clip_seconds}` : `≥ ${s.min_clip_seconds}`}s/Clip · `:""}alle {s.interval_minutes} min · {s.blocks} volle Blöcke · {s.queued} an Kitty übergeben</p>{s.chat_status&&<p className="text-xs text-muted">{s.chat_status}</p>}{s.error&&<p className="text-xs text-muted">{s.error}</p>}</div>{['connecting','recording'].includes(s.status)&&<button className="btn-ghost" disabled={busy} onClick={async()=>{setBusy(true);try{await call(`/live/${s.id}/stop`,{});setState(await call<State>('/live'))}catch(e){setError(String(e))}finally{setBusy(false)}}}>Stoppen</button>}
      {!!s.recording_blocks?.length&&<details className="w-full text-sm"><summary className="cursor-pointer text-muted">Einzelne Aufnahmeabschnitte · {gb(s.recording_blocks.reduce((n,b)=>n+b.raw_bytes+b.source_bytes,0))}</summary>
      {s.recording_blocks.map(b=><div key={b.index} className="flex gap-2 flex-wrap items-center border-t border-raised/60 mt-2 pt-2"><div className="flex-1"><p>Abschnitt {b.index+1} · {(b.start/60).toFixed(1)}–{(b.end/60).toFixed(1)} min</p><p className="text-xs text-muted">Rohdatei {gb(b.raw_bytes)} · MP4 {gb(b.source_bytes)}</p></div>
      {!!b.raw_bytes&&!!b.source_bytes&&<button className="btn-ghost" disabled={busy||['connecting','recording'].includes(s.status)} onClick={()=>{if(window.confirm('Nur TS-Rohdatei löschen? Original-MP4, Kontext und fertige Clips bleiben erhalten.'))void action(`/live/${s.id}/blocks/${b.index}/delete`,{include_source:false})}}>Rohdatei löschen</button>}
      <button className="btn-ghost" disabled={busy||['connecting','recording'].includes(s.status)} onClick={()=>{if(window.confirm('TS und Original-MP4 dieses Abschnitts endgültig löschen? Fertige Clips bleiben, aber neuer Vor-/Nachlauf und erneutes Rendern können danach fehlen.'))void action(`/live/${s.id}/blocks/${b.index}/delete`,{include_source:true})}}>Original löschen</button></div>)}
      <p className="text-xs text-muted">Laufende Aufnahmen und wartende/aktive Aufträge sind geschützt. Fertige Clips werden nicht gelöscht.</p></details>}</div>)}</div>
    {state?.sessions.length===0&&<p className="text-muted text-sm">Noch keine Aufnahmen.</p>}
  </div>
}
