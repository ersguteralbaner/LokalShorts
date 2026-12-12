import {useEffect, useState} from 'react'
import {tikTokRequest, tikTokLocal, type TikTokItem, type TikTokState} from '../lib/tiktok'

const activities: Record<string,string> = {setup:'Autotok / Chromium wird installiert …',login:'Bitte im Browserfenster am PC anmelden (QR-Code möglich).',check:'Kontositzung wird geprüft …',upload:'Upload-Warteschlange läuft …'}
const labels: Record<string,string> = {staged:'Bereit',queued:'In Warteschlange',running:'Upload läuft',scheduled:'Bei TikTok eingeplant',sent:'An TikTok übergeben',failed:'Fehlgeschlagen – erneut vorbereiten',check:'Status auf TikTok prüfen',ready:'Verbunden',login:'Anmeldung läuft'}

function Item({item, accounts, busy, onPrepare, onRemove, onOpen}: {item:TikTokItem;accounts:string[];busy:boolean;onPrepare:(body:unknown)=>Promise<void>;onRemove:()=>Promise<void>;onOpen:()=>void}): JSX.Element {
  const [caption,setCaption] = useState(item.caption)
  const [account,setAccount] = useState('')
  const [visibility,setVisibility] = useState<'public'|'private'>('private')
  const [schedule,setSchedule] = useState('')
  const [comments,setComments] = useState(true)
  const [duet,setDuet] = useState(false)
  const [stitch,setStitch] = useState(false)
  const [ai,setAi] = useState(false)
  const editable = ['staged','failed'].includes(item.status)
  const target = accounts.includes(account) ? account : accounts[0] || ''
  let opts: {account?:string;schedule?:string} = {}
  try {opts=JSON.parse(item.options)} catch { /* old entry */ }
  return <div className="rounded-xl bg-surface border border-raised/60 p-4 flex flex-col gap-3">
    <div className="flex gap-3 items-center"><div className="min-w-0 flex-1"><div className="font-semibold break-words">{item.title}</div><div className="text-xs text-accent">{labels[item.status] || item.status}</div></div><button className="btn-ghost text-xs" onClick={onOpen}>Clip öffnen</button></div>
    {item.error && <p className="text-xs text-amber-400">{item.error}</p>}
    {editable ? <>
      <label className="text-sm">Beschreibung / Hashtags<textarea className="input w-full mt-1" rows={3} maxLength={2200} value={caption} onChange={e=>setCaption(e.target.value)}/><span className="text-xs text-muted">{caption.length}/2200</span></label>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <label className="text-sm">Konto<select className="input w-full mt-1" value={target} onChange={e=>setAccount(e.target.value)}>{!accounts.length && <option value="">Kein Konto</option>}{accounts.map(a=><option key={a}>{a}</option>)}</select></label>
        <label className="text-sm">Sichtbarkeit<select className="input w-full mt-1" value={visibility} onChange={e=>setVisibility(e.target.value==='public'?'public':'private')}><option value="private">Privat</option><option value="public">Öffentlich</option></select></label>
        <label className="text-sm">Zeitpunkt (optional)<input className="input w-full mt-1" type="datetime-local" value={schedule} onChange={e=>setSchedule(e.target.value)}/></label>
      </div>
      <div className="flex gap-4 flex-wrap text-sm">{([{name:'Kommentare',v:comments,set:setComments},{name:'Duett',v:duet,set:setDuet},{name:'Stitch',v:stitch,set:setStitch},{name:'KI-Kennzeichnung',v:ai,set:setAi}]).map(o=><label key={o.name}><input type="checkbox" checked={o.v} onChange={e=>o.set(e.target.checked)}/> {o.name}</label>)}</div>
      <div className="flex gap-2 flex-wrap"><button className="btn-primary" disabled={busy || !target || !caption.trim()} onClick={()=>void onPrepare({account:target,caption:caption.trim(),visibility,schedule:schedule?new Date(schedule).toISOString():'',allow_comment:comments,allow_duet:duet,allow_stitch:stitch,ai_label:ai})}>Zur Upload-Warteschlange</button><button className="btn-ghost" disabled={busy} onClick={()=>void onRemove()}>Entfernen</button></div>
    </> : <><p className="text-sm whitespace-pre-wrap break-words">{item.caption}</p><p className="text-xs text-muted">{opts.account || ''} {opts.schedule ? '· '+new Date(opts.schedule).toLocaleString('de-DE') : ''} {item.video_id ? '· ID '+item.video_id : ''}</p>{item.status==='queued' && <button className="btn-ghost self-start" disabled={busy} onClick={()=>void onRemove()}>Aus Warteschlange entfernen</button>}</>}
  </div>
}

export default function TikTokManager({onOpenClip}:{onOpenClip:(id:number)=>void}): JSX.Element {
  const [state,setState] = useState<TikTokState|null>(null)
  const [error,setError] = useState('')
  const [name,setName] = useState('')
  const [pending,setPending] = useState(false)
  const local = tikTokLocal()
  const refresh = async ():Promise<void> => {try{setState(await tikTokRequest<TikTokState>())}catch(e){setError(String(e))}}
  useEffect(()=>{if(!local)return;void refresh();const timer=window.setInterval(()=>void refresh(),2000);return()=>window.clearInterval(timer)},[local])
  const action = async (path:string,method='POST',body?:unknown):Promise<void> => {setPending(true);setError('');try{await tikTokRequest(path,method,body);await refresh()}catch(e){setError(String(e))}finally{setPending(false)}}
  const busy = pending || !!state?.activity
  const accounts = (state?.accounts || []).filter(a=>a.status==='ready').map(a=>a.name)
  const count = (state?.items || []).filter(i=>i.status==='queued').length
  return <div className="max-w-5xl mx-auto p-6 space-y-5"><h1 className="text-2xl font-bold">TikTok Manager <span className="text-xs text-muted">Beta</span></h1>
    {!local ? <p className="text-sm text-amber-400">Nur am PC über localhost verfügbar. Die passwortfreie LAN-Oberfläche erhält keinen Zugriff auf TikTok-Konten oder Uploads.</p> : <>
      <p className="text-sm text-muted">Lokale Integration von autotok (inoffizielle TikTok-Schnittstelle). Uploads nur für Inhalte, die du veröffentlichen darfst. TikTok kann Anmeldungen oder Uploads ablehnen.</p>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {state?.notice && <p role="status" className="text-sm text-accent">{state.notice}</p>}
      {state?.activity && <p role="status" className="text-sm text-amber-400">{activities[state.activity] || state.activity}</p>}
      {!state ? <p className="text-muted">Lade TikTok Manager …</p> : !state.installed ? <button className="btn-primary" disabled={busy} onClick={()=>void action('/setup')}>Autotok installieren (einmalig)</button> : <>
        <div className="rounded-xl bg-surface border border-raised/60 p-4 space-y-3"><h2 className="font-semibold">TikTok-Konten</h2><div className="flex flex-wrap gap-2"> <input className="input" placeholder="Kontoname / Alias" value={name} onChange={e=>setName(e.target.value)} maxLength={48}/><button className="btn-primary" disabled={busy || !/^[A-Za-z0-9_-]{1,48}$/.test(name)} onClick={()=>void action('/login','POST',{name})}>Konto verbinden</button></div>{state.accounts.map(a=><div key={a.name} className="flex gap-2 items-center text-sm"><span className="flex-1">{a.name} · {labels[a.status] || a.status}</span><button className="btn-ghost" disabled={busy} onClick={()=>void action('/check','POST',{name:a.name})}>Prüfen</button><button className="btn-ghost" disabled={busy} onClick={()=>void action('/login','POST',{name:a.name})}>Neu anmelden</button></div>)}</div>
      </>}
      <div className="flex items-center justify-between flex-wrap gap-3"><h2 className="text-lg font-semibold">Clips ({state?.items.length || 0})</h2><button className="btn-primary" disabled={busy || !count || !state?.installed} onClick={()=>{if(window.confirm(`${count} vorbereitete Clip(s) jetzt an TikTok senden? Sichtbarkeit und Zeitplanung werden wie eingestellt übernommen.`))void action('/start')}}>Uploads starten ({count})</button></div>
      <p className="text-xs text-muted">Zeitplanung: 16 Minuten bis 10 Tage im Voraus. Bei unklarem Upload-Ergebnis wird die Warteschlange angehalten, um doppelte Posts zu vermeiden.</p>
      {state && !state.items.length && <p className="text-muted text-sm">Im Clip Editor fertige Clips an den TikTok Manager senden.</p>}
      {state?.items.map(i=><Item key={i.clip_id} item={i} accounts={accounts} busy={busy} onPrepare={body=>action(`/items/${i.clip_id}/prepare`,'POST',body)} onRemove={()=>action(`/items/${i.clip_id}`,'DELETE')} onOpen={()=>onOpenClip(i.clip_id)}/>)}
    </>}
  </div>
}
