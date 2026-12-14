import { useEffect, useState } from 'react'
import { api, type SendQueueItem } from '../lib/api'
import { earliestSchedule, localInputToUtc, localTimeZone, type YouTubeStatus } from '../lib/youtube'

const LABEL: Record<string, string> = {
  ready: 'Bereit', rendering: 'Änderungen werden gerendert', queued: 'Upload wartet', running: 'Upload läuft', done: '✓ An YouTube übergeben',
  failed: 'Fehlgeschlagen', cancelled: 'Abgebrochen', missing: 'Datei fehlt – erneut hinzufügen',
  duplicate: 'Bereits hochgeladen / in Upload', unknown: 'Status unbekannt', interrupted: 'Unterbrochen – YouTube Studio prüfen',
  rejected: 'Von YouTube abgelehnt', locked_private: 'Privat – YouTube Studio prüfen', schedule_unconfirmed: 'Termin nicht bestätigt – YouTube Studio prüfen'
}
const formatTime = (iso: string): string => new Date(iso).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' })

export default function SendQueue({ onOpenClip }: { onOpenClip: (videoId: string, clipId?: number) => void }): JSX.Element {
  const [items, setItems] = useState<SendQueueItem[]>([])
  const [yt, setYt] = useState<YouTubeStatus | null>(null)
  const [channel, setChannel] = useState('')
  const [start, setStart] = useState(() => earliestSchedule(61))
  const [gap, setGap] = useState('1')
  const [unit, setUnit] = useState('60')
  const [excluded, setExcluded] = useState<number[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [focusedId, setFocusedId] = useState<number | null>(null)
  const [dirty, setDirty] = useState(false)
  const refresh = async (): Promise<void> => {
    const r = await api.sendQueue(); setItems(r.items); setLoaded(true)
  }
  useEffect(() => {
    const read = (): void => { void refresh().catch(e => setError(String(e))) }
    const readYt = (): void => { void api.youtubeStatus().then(s => {
      setYt(s)
      setChannel(c => c && (s.accounts ?? []).some(a => a.id === c) ? c : (s.accounts?.find(a => a.default)?.id || s.accounts?.[0]?.id || s.channel?.id || ''))
    }).catch(e => setError(String(e))) }
    read(); readYt()
    const id = setInterval(read, 3000); const yid = setInterval(readYt, 15000)
    return () => { clearInterval(id); clearInterval(yid) }
  }, [])
  const focused = items.find(x => x.clip_id === focusedId) || items[0]
  useEffect(() => { if (focused && focusedId !== focused.clip_id) { setFocusedId(focused.clip_id); setDirty(false) } }, [focused?.clip_id, focusedId])
  const choose = (id: number): void => {
    if (busy || focused?.clip_id === id) return
    if (dirty && !window.confirm('Ungespeicherte Upload-Daten verwerfen?')) return
    setDirty(false); setFocusedId(id)
  }
  const remove = (item: SendQueueItem): void => {
    if (!window.confirm('Clip nur aus dem YT Manager entfernen? Die Videodatei bleibt erhalten. Bereits geplante YouTube-Videos bleiben unverändert.')) return
    void run(async () => {
      await api.sendRemove(item.clip_id)
      setExcluded(cur => cur.filter(id => id !== item.clip_id))
      if (focused?.clip_id === item.clip_id) { setDirty(false); setFocusedId(items.find(x=>x.clip_id!==item.clip_id)?.clip_id ?? null) }
      setNotice('Clip aus dem YT Manager entfernt.')
    })
  }
  const pending = items.filter(x => x.status === 'ready')
  const selected = pending.filter(x => !excluded.includes(x.clip_id))
  const startIso = localInputToUtc(start)
  const minutes = Number(gap) * Number(unit)
  const valid = !!startIso && Date.parse(startIso) >= Date.now() + 15 * 60_000 && Number.isInteger(minutes) && minutes >= 1 && minutes <= 525600 && !!selected.length && Date.parse(startIso) + (selected.length - 1) * minutes * 60_000 <= Date.now() + 730 * 86400_000
  const preview = valid && startIso ? selected.map((c,i) => ({...c, time: new Date(Date.parse(startIso) + i * minutes * 60_000).toISOString()})) : []
  const accounts = yt?.accounts?.length ? yt.accounts : yt?.channel ? [yt.channel] : []
  const run = async (fn: () => Promise<unknown>): Promise<void> => {
    setBusy(true); setError(''); setNotice('')
    try { await fn(); await refresh() } catch(e) { setError(String(e)) }
    finally { setBusy(false) }
  }
  const schedule = (): void => {
    if (!valid || !startIso || !channel || !yt?.connected || busy || dirty) return
    const name = accounts.find(a => a.id === channel)?.title || channel
    if (!window.confirm(`${selected.length} Clips jetzt zu ${name} hochladen und zur öffentlichen Veröffentlichung einplanen?\nErster: ${formatTime(preview[0].time)}\nLetzter: ${formatTime(preview[preview.length - 1].time)}`)) return
    void run(async () => {
      const result = await api.sendSchedule({clip_ids:selected.map(x=>x.clip_id), channel_id:channel, start_at:startIso, gap_minutes:minutes})
      setNotice(`${result.started.length} Upload-Aufträge erstellt. Bitte warten, bis die Uploads abgeschlossen sind.`)
    })
  }
  return <div className="p-6 space-y-4 max-w-[1600px] w-full mx-auto">
    <h1 className="text-2xl font-bold">YT Manager</h1>
    <p className="text-sm text-muted">Fertige Clips sammeln, sortieren und gemeinsam direkt bei YouTube einplanen. Noch wird nichts veröffentlicht, wenn du Clips zur Liste hinzufügst.</p>
    <section className="card space-y-3">
      <h2 className="font-semibold">Veröffentlichungsplan</h2>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <label className="text-sm space-y-1">YouTube-Kanal<select className="input w-full" value={channel} disabled={busy} onChange={e=>setChannel(e.target.value)}><option value="">Kanal auswählen</option>{accounts.map(a=><option key={a.id} value={a.id}>{a.title || a.handle || a.id}</option>)}</select></label>
        <label className="text-sm space-y-1">Startzeitpunkt<input className="input w-full" type="datetime-local" value={start} min={earliestSchedule(16)} disabled={busy} onChange={e=>setStart(e.target.value)}/></label>
        <label className="text-sm space-y-1">Abstand zwischen Clips<div className="flex gap-2"><input className="input w-full min-w-0" type="number" min="0.01" step="any" value={gap} disabled={busy} onChange={e=>setGap(e.target.value)}/><select className="input" value={unit} disabled={busy} onChange={e=>setUnit(e.target.value)}><option value="1">Minuten</option><option value="60">Stunden</option><option value="1440">Tage</option></select></div></label>
      </div>
      <p className="text-xs text-muted">Zeitzone: {localTimeZone()} · Upload erfolgt sofort, Veröffentlichung zum geplanten Zeitpunkt. Genügend Vorlauf einplanen (mind. 15 Minuten, bei vielen Clips mehr). Nach erfolgreichem Upload kann der PC ausgeschaltet werden.</p>
      {!yt?.connected && <button className="btn-ghost text-amber-400" onClick={()=>window.dispatchEvent(new Event('open-settings'))}>YouTube in den Einstellungen verbinden →</button>}
      {selected.length>0 && !valid && <p className="text-sm text-amber-400">Bitte einen gültigen zukünftigen Startzeitpunkt und Abstand wählen.</p>}
      <div className="flex flex-wrap gap-2 items-center"><button className="btn-accent" disabled={busy || dirty || !valid || !channel || !yt?.connected} onClick={schedule}>{busy ? 'Bitte warten…' : `${selected.length} Clips auf YouTube einplanen`}</button><span className="text-sm text-muted">{yt?.quota ? `Upload-Kontingent laut App: ${yt.quota.remaining}` : ''}</span></div>
      {dirty && <p className="text-sm text-amber-400">Bitte Upload-Daten speichern oder verwerfen, bevor du Clips einplanst.</p>}
      {error && <p role="alert" className="text-sm text-red-400 break-words">{error}</p>}
      {notice && <p role="status" className="text-sm text-accent">{notice}</p>}
    </section>
    <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(320px,0.85fr)] gap-4 items-start">
    <section className="card space-y-2 min-w-0">
      <div className="flex justify-between items-center"><h2 className="font-semibold">Clip-Liste ({items.length})</h2><button className="btn-ghost text-xs" disabled={busy} onClick={()=>setExcluded(excluded.length ? [] : pending.map(x=>x.clip_id))}>{excluded.length ? 'Alle auswählen' : 'Alle abwählen'}</button></div>
      {loaded && !items.length && <p className="text-muted text-sm">Noch keine Clips. Im Clip Editor auf „An YT Manager senden“ klicken.</p>}
      {items.map(item => {
        const slot = preview.find(x=>x.clip_id===item.clip_id)
        return <div key={item.clip_id} className={`rounded-lg border p-3 flex flex-wrap items-center gap-3 ${focused?.clip_id===item.clip_id ? 'border-accent bg-raised/40' : 'border-raised/60'}`}>
          {item.status==='ready' && <input aria-label="Clip auswählen" type="checkbox" checked={!excluded.includes(item.clip_id)} disabled={busy} onChange={e=>setExcluded(cur=>e.target.checked?cur.filter(id=>id!==item.clip_id):[...cur,item.clip_id])}/>}
          <div className="flex-1 min-w-[180px] space-y-1"><button className="text-left font-medium hover:text-accent break-words w-full" aria-pressed={focused?.clip_id===item.clip_id} disabled={busy} onClick={()=>choose(item.clip_id)}>{item.title}</button><p className={`text-xs ${item.status === 'done' ? 'text-emerald-400 font-semibold' : 'text-muted'}`}>{LABEL[item.status] || item.status}{item.channel_id ? ` · ${accounts.find(a=>a.id===item.channel_id)?.title || item.channel_id}` : ''}</p>{item.error && <p className="text-xs text-red-400 break-words">{item.error}</p>}{item.youtube_id && <button className="text-xs text-accent" onClick={()=>void window.studio.openExternal(`https://studio.youtube.com/video/${encodeURIComponent(item.youtube_id)}/edit`)}>YouTube Studio ↗</button>}</div>
          <div className="text-sm text-accent min-w-[130px]">{slot ? formatTime(slot.time) : item.publish_at ? formatTime(item.publish_at) : '—'}</div>
          {!item.job_id && <><button className="btn-ghost" title="Nach oben" disabled={busy} onClick={()=>void run(()=>api.sendMove(item.clip_id,-1))}>↑</button><button className="btn-ghost" title="Nach unten" disabled={busy} onClick={()=>void run(()=>api.sendMove(item.clip_id,1))}>↓</button></>}
          {!['queued','running','rendering'].includes(item.status) && <button className="btn-ghost text-xs" disabled={busy} title="Nur aus YT Manager entfernen" onClick={()=>remove(item)}>✕ Entfernen</button>}
        </div>
      })}
      <p className="text-xs text-muted">Entfernen löscht weder die Clip-Datei noch einen YouTube-Upload. Bei einem fehlgeschlagenen Upload vor einem erneuten Senden in YouTube Studio prüfen, ob bereits ein Video angelegt wurde.</p>
    </section>
    {focused && <ClipDetails key={focused.clip_id} item={focused} busy={busy} dirty={dirty} setDirty={setDirty}
      publishAt={preview.find(x=>x.clip_id===focused.clip_id)?.time || focused.publish_at}
      channelName={accounts.find(a=>a.id===(focused.channel_id || channel))?.title || focused.channel_id || channel}
      onRemove={()=>remove(focused)} onOpenClip={()=>onOpenClip(focused.video_id,focused.clip_id)}
      onSave={async data=>{
        setBusy(true); setError(''); setNotice('')
        try { await api.sendMetadata(focused.clip_id,data); await refresh(); setDirty(false); setNotice('Upload-Daten gespeichert.') }
        catch(e) { setError(String(e)) }
        finally { setBusy(false) }
      }}/>}
    </div>
  </div>
}

function ClipDetails({item,busy,dirty,setDirty,publishAt,channelName,onSave,onRemove,onOpenClip}: {
  item: SendQueueItem; busy: boolean; dirty: boolean; setDirty: (v:boolean)=>void
  publishAt: string; channelName: string
  onSave: (data:{title:string;description:string;tags:string[]})=>Promise<void>
  onRemove: ()=>void; onOpenClip: ()=>void
}): JSX.Element {
  const [title,setTitle] = useState(item.title)
  const [description,setDescription] = useState(item.description)
  const savedTags = item.tags.join(', ')
  const [tags,setTags] = useState(savedTags)
  const [videoError,setVideoError] = useState(false)
  useEffect(()=>{
    if (!dirty) { setTitle(item.title); setDescription(item.description); setTags(savedTags) }
  },[item.title,item.description,savedTags,dirty])
  const editable = item.status==='ready' && !item.job_id && !busy
  return <section className="card space-y-3 min-w-0 lg:sticky lg:top-4">
    <div className="flex justify-between items-center gap-2"><h2 className="font-semibold">Clip-Vorschau & Upload-Daten</h2><span className="text-xs text-muted">{Math.round(item.duration)} s</span></div>
    {item.has_video && !videoError ? <video key={item.clip_id} className="w-full max-h-[440px] bg-black rounded-lg object-contain" src={api.mediaUrl(item.clip_id)} controls playsInline preload="metadata" onError={()=>setVideoError(true)}/>
      : <div className="rounded-lg bg-black/30 p-6 text-sm text-muted text-center">Gerendertes Video nicht verfügbar.</div>}
    {item.hook_rendered === false && <p role="status" className="text-sm text-amber-300">Die automatische Hookline wurde in diesem Render ausgeblendet. Du kannst sie im Clip Editor manuell platzieren und erneut rendern.</p>}
    <div className="text-xs text-muted space-y-1"><p>Status: {LABEL[item.status] || item.status}</p><p>Kanal: {channelName || 'Noch nicht ausgewählt'}</p><p>Veröffentlichung: {publishAt ? formatTime(publishAt) : 'Noch nicht eingeplant'}</p></div>
    <label className="block text-sm space-y-1">Titel <span className="text-xs text-muted">{title.length}/100</span><input className="input w-full" value={title} maxLength={100} disabled={!editable} onChange={e=>{setTitle(e.target.value);setDirty(true)}}/></label>
    <label className="block text-sm space-y-1">Beschreibung <span className="text-xs text-muted">{description.length}/5000</span><textarea className="input w-full min-h-[100px] resize-y" value={description} maxLength={5000} disabled={!editable} onChange={e=>{setDescription(e.target.value);setDirty(true)}}/></label>
    <label className="block text-sm space-y-1">Tags / Hashtags<textarea className="input w-full min-h-[64px] resize-y" value={tags} disabled={!editable} onChange={e=>{setTags(e.target.value);setDirty(true)}}/></label>
    <p className="text-xs text-muted">Tags mit Komma trennen. Die App ergänzt wie bisher den Kanal-Hashtag und den allgemeinen Beschreibungstext beim Upload. Änderungen gelten nur für den YT Manager.</p>
    {editable && <div className="flex flex-wrap gap-2"><button className="btn-accent" disabled={!dirty || !title.trim()} onClick={()=>void onSave({title,description,tags:tags.split(',').map(t=>t.trim()).filter(Boolean)})}>Upload-Daten speichern</button><button className="btn-ghost" disabled={!dirty} onClick={()=>{setTitle(item.title);setDescription(item.description);setTags(savedTags);setDirty(false)}}>Verwerfen</button></div>}
    <div className="flex flex-wrap gap-2 border-t border-raised/60 pt-3"><button className="btn-ghost text-xs" disabled={!item.video_id || busy} onClick={onOpenClip}>Im Clip Editor öffnen</button>{!['queued','running','rendering'].includes(item.status) && <button className="btn-ghost text-xs text-red-400" disabled={busy} onClick={onRemove}>✕ Aus YT Manager entfernen</button>}</div>
  </section>
}
