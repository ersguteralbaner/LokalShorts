import { useEffect, useRef, useState } from 'react'
import { API_BASE } from '../lib/api'
import type { Cutscene, Word } from '../lib/types'

type Asset = { id: string; thumb: string | null; author: string; page: string; provider: string; keyword?: string; query?: string }
type Suggestion = { start: number; end: number; query: string; reason: string; keyword?: string }

async function call<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(API_BASE + path, body instanceof File ? { method: 'POST', body } : body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' ? error.detail : `HTTP ${response.status}`)
  }
  return response.json() as Promise<T>
}

export function CutscenesProvider({ onConfigured }: { onConfigured?: (configured: boolean) => void }): JSX.Element {
  const [configured, setConfigured] = useState<boolean>()
  const [key, setKey] = useState('')
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    void call<{ configured: boolean }>('/cutscenes/provider').then(r=>{
      setConfigured(r.configured)
      onConfigured?.(r.configured)
    }).catch(e=>setNote(e.message))
  }, [onConfigured])
  const save = async (): Promise<void> => {
    setSaving(true)
    setNote('')
    try {
      const state = await call<{ configured: boolean }>('/cutscenes/provider',{key})
      setConfigured(state.configured)
      onConfigured?.(state.configured)
      setKey('')
    } catch (e) { setNote(String(e)) }
    finally { setSaving(false) }
  }
  return <details className="text-sm space-y-2" open={configured===false || undefined}>
    <summary className="cursor-pointer">Pixabay {configured ? 'eingerichtet' : 'einrichten'}</summary>
    <div className="flex flex-wrap gap-2 items-center">
      <a className="underline" href="https://pixabay.com/api/docs/" target="_blank" rel="noreferrer">Stock-Medien von Pixabay</a>
      <input className="input !w-auto" type="password" autoComplete="off" aria-label="Pixabay-API-Schlüssel"
        placeholder="Pixabay-API-Schlüssel" value={key} onChange={e=>setKey(e.target.value)} />
      <button type="button" className="btn-ghost" disabled={saving || !key.trim()} onClick={()=>void save()}>Schlüssel speichern</button>
    </div>
    {note && <p role="status">{note}</p>}
  </details>
}

const COMMON = new Set('aber auch alle dass dann dein denn dich dies doch eine ganz habe hier ich immer kann kein man mein muss ohne sehr sind über und unter vom von wann weil wenn wird wir zum'.split(' '))
const important = (word: string): boolean => {
  const letters = word.trim().replace(/[^\p{L}]/gu,'')
  return letters.length >= 4 && !COMMON.has(letters.toLowerCase())
}
const tag = (word: string): string => word.trim().replace(/\s+/g,' ').toLocaleLowerCase().replace(/ß/g,'ss')
const tags = (text: string): string[] => text.split(',').map(part=>part.trim()).filter(Boolean)
const tokens = (text: string): string => tag(text.replace(/[^\p{L}\p{M}\p{N}]+/gu,' '))
const roundTime = (time: number): number => Math.round(time * 1000) / 1000

function groupFavorites(assets: Asset[]): Asset[] {
  const grouped = new Map<string, Asset>()
  for (const asset of assets) {
    const existing = grouped.get(asset.id)
    if (existing) {
      existing.keyword = [existing.keyword,asset.keyword].filter(Boolean).join(', ')
    } else {
      grouped.set(asset.id,{...asset})
    }
  }
  return [...grouped.values()]
}

export default function CutscenesPanel({ clipId, words, duration, scenes, landscape, onChange, onSeek, onSeekScene }: {
  clipId: number
  words: Word[]
  duration: number
  scenes: Cutscene[]
  landscape: boolean
  onChange: (scenes: Cutscene[]) => void
  onSeek: (seconds: number) => void
  onSeekScene: (seconds: number) => void
}): JSX.Element {
  const [query, setQuery] = useState('')
  const [keyword, setKeyword] = useState('')
  const [kind, setKind] = useState('video')
  const [start, setStart] = useState(0)
  const [end, setEnd] = useState(Math.min(2.2,duration))
  const [results, setResults] = useState<Asset[]>([])
  const [uploads, setUploads] = useState<Asset[]>([])
  const [favorites, setFavorites] = useState<Asset[]>([])
  const [showAllFavorites, setShowAllFavorites] = useState(false)
  const [suggestions, setSuggestions] = useState<Suggestion[]>([])
  const [credits, setCredits] = useState<Record<string,Asset>>({})
  const [preview, setPreview] = useState<string>()
  const [configured, setConfigured] = useState<boolean>()
  const fileInput = useRef<HTMLInputElement>(null)
  const searchVersion = useRef(0)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [fallbackWords, setFallbackWords] = useState<Word[]>([])
  useEffect(() => {
    void call<Asset[]>('/cutscenes/uploads').then(setUploads).catch(()=>{})
    void call<Asset[]>('/cutscenes/favorites').then(setFavorites).catch(()=>{})
  }, [])
  useEffect(() => {
    if (words.length) return
    void call<{ words: Word[] }>(`/clips/${clipId}/words?approximate=true`)
      .then(result=>setFallbackWords(result.words)).catch(()=>{})
  }, [clipId, words.length])
  const transcript = words.length ? words : fallbackWords
  useEffect(() => {
    for (const id of new Set(scenes.map(s=>s.id))) {
      void call<Asset>('/cutscenes/assets/'+id).then(asset=>setCredits(prev=>({...prev,[id]:asset}))).catch(()=>{})
    }
  }, [scenes])
  const work = async (fn:()=>Promise<void>): Promise<void> => {
    setBusy(true)
    setNote('')
    try { await fn() } catch(e) { setNote(String(e)) }
    finally { setBusy(false) }
  }
  const resetSearchResults = (): number => {
    setPreview(undefined)
    setResults([])
    setNote('')
    return ++searchVersion.current
  }
  const search = (text: string): void => {
    if (!text.trim() || busy) return
    const version = resetSearchResults()
    void work(async()=>{
      try {
        const hits = await call<Asset[]>(`/cutscenes/search?query=${encodeURIComponent(text)}&kind=${kind}&landscape=${landscape}`)
        if (version !== searchVersion.current) return
        setResults(hits)
        if (!hits.length) setNote('Keine Treffer. Probiere einen anderen Suchbegriff oder Medientyp.')
      } catch (error) {
        if (version === searchVersion.current) throw error
      }
    })
  }
  const pick = (text:string,a:number,b:number,originalWord=''):void => {
    onSeek(a)
    setQuery(text)
    setKeyword(originalWord)
    setShowAllFavorites(false)
    setStart(roundTime(a))
    setEnd(roundTime(b))
    if (configured) search(text)
    else resetSearchResults()
  }
  const canInsert = start >= 0 && end <= duration+.001 && end-start >= .2 && end-start <= 8 && scenes.length < 24
  const activeTags = tags([keyword,query].join(',')).map(tokens).filter(Boolean)
  const transcriptText = ' '+tokens(transcript.map(word=>word.word).join(' '))+' '
  const matchingFavorites = favorites.filter(asset=>{
    const term = tokens(asset.keyword || '')
    return term && (activeTags.length ? activeTags.includes(term) : transcriptText.includes(' '+term+' '))
  })
  const shownFavorites = groupFavorites(showAllFavorites ? favorites : matchingFavorites)
  const shownFavoriteIds = new Set(shownFavorites.map(asset=>asset.id))
  const shownUploads = uploads.filter(asset=>!shownFavoriteIds.has(asset.id))
  const shownResults = results.filter(asset=>!shownFavoriteIds.has(asset.id))
  const insert = (asset: Asset): void => {
    void work(async()=>{
      await call<Asset>('/cutscenes/assets/'+asset.id,{})
      onChange([...scenes,{id:asset.id,start,end,
        query:asset.keyword ? asset.query || asset.author : asset.provider === 'Eigene Datei' ? asset.author : query,
        keyword:keyword.trim() || asset.keyword || undefined}])
      setPreview(asset.id)
    })
  }
  const pexels = kind === 'video' ? '/search/videos/' : '/search/'
  const externalUrl = `https://www.pexels.com${query.trim() ? pexels + encodeURIComponent(query.trim()) + '/' : kind === 'video' ? '/videos/' : '/'}`
  const previewAsset = [...shownFavorites,...uploads,...results].find(asset=>asset.id===preview)
  const cards = (assets: Asset[]): JSX.Element[] => assets.map(asset=><li key={asset.id+'|'+(asset.keyword || '')} className="rounded border border-raised p-2 space-y-1">
    {asset.thumb && <img loading="lazy" className="h-24 w-full rounded object-cover"
      src={`${API_BASE}/cutscenes/assets/${asset.id}/thumbnail`} alt="" />}
    {asset.page
      ? <a className="block text-xs underline" href={asset.page} target="_blank" rel="noreferrer">{asset.author} · {asset.provider}</a>
      : <span className="block text-xs">{asset.author}</span>}
    {asset.keyword && <span className="block text-xs text-accent">{asset.keyword}</span>}
    {asset.query && asset.query !== asset.author && <span className="block text-xs text-muted">{asset.query}</span>}
    <div className="flex flex-wrap gap-2">
      <button type="button" className="btn-ghost" onClick={()=>{setNote('');setPreview(preview===asset.id ? undefined : asset.id)}}>
        {preview===asset.id ? 'Vorschau schließen' : 'Vorschau'}
      </button>
      <button type="button" className="btn-ghost" disabled={busy || !canInsert} onClick={()=>insert(asset)}>Einfügen</button>
    </div>
  </li>)
  const change = (i:number, patch:Partial<Cutscene>):void => onChange(scenes.map((s,n)=>n===i?{...s,...patch}:s))
  return <section data-original-context className="space-y-4">
    <CutscenesProvider onConfigured={setConfigured} />
    <div className="flex justify-between gap-2 items-center">
      <h3 className="font-semibold">Transkript</h3>
      <button type="button" className="btn-ghost" disabled={busy} onClick={()=>void work(async()=>{
        const items=await call<Suggestion[]>(`/clips/${clipId}/cutscenes/suggestions`,{})
        setSuggestions(items)
        if (!items.length) setNote('Keine passenden KI-Vorschläge für diesen Clip.')
      })}>KI-Vorschläge</button>
    </div>
    {transcript.length ? <div className="max-h-44 overflow-auto rounded border border-raised p-2 leading-8 text-sm">
      {transcript.map((word,i)=>important(word.word) ?
        <button type="button" key={i} title={`Bei ${word.start.toFixed(1)} Sekunden suchen`}
          disabled={busy} className="mx-0.5 rounded bg-sky-400/15 px-1 text-sky-300 hover:bg-sky-400/30"
          onClick={()=>{
            const text = word.word.trim().replace(/[.,!?;:]+$/,'')
            pick(text,word.start,Math.min(duration,word.start+2.2),text)
          }}>{word.word.trim()}</button>
        : <span key={i}>{word.word.trim()} </span>)}
    </div> : <p className="text-sm text-muted">Für diesen Clip sind keine Wort-Zeitstempel verfügbar.</p>}
    {suggestions.length>0 && <ul aria-label="KI-Vorschläge" className="space-y-1">
      {suggestions.map((s,i)=><li key={i} className="flex flex-wrap items-center gap-2">
        <button type="button" className="btn-ghost" disabled={busy} onClick={()=>pick(s.query,s.start,s.end,s.keyword)}>{s.start.toFixed(1)} s · {s.keyword ? s.keyword+' · ' : ''}{s.query}</button>
        <span className="text-sm text-muted">{s.reason}</span>
      </li>)}
    </ul>}
    <form className="flex flex-wrap gap-2 items-center" onSubmit={e=>{e.preventDefault();if (configured !== false) search(query)}}>
      <input className="input !w-auto grow" aria-label="Stock-Suchbegriff" maxLength={100} value={query}
        onChange={e=>{setQuery(e.target.value);setShowAllFavorites(false);resetSearchResults()}} placeholder="Stock-Suchbegriff" />
      <select className="input !w-auto" aria-label="Medientyp" value={kind}
        onChange={e=>{setKind(e.target.value);resetSearchResults()}}>
        <option value="video">Videos</option><option value="photo">Bilder</option>
      </select>
      <button type="submit" className="btn-accent" disabled={busy || configured===false || !query.trim()}>Pixabay suchen</button>
      <a className="btn-ghost" href={externalUrl} target="_blank" rel="noreferrer">Auf Pexels suchen</a>
      <button type="button" className="btn-ghost" disabled={busy} onClick={()=>fileInput.current?.click()}>Videodatei laden</button>
      <input type="file" ref={fileInput} hidden accept="video/*,.mkv,.avi,.mpg,.mpeg" onChange={event=>{
        const file = event.target.files?.[0]
        event.target.value = ''
        if (!file) return
        void work(async()=>{
          const asset = await call<Asset>(`/cutscenes/uploads?name=${encodeURIComponent(file.name)}`,file)
          setUploads(current=>[asset,...current.filter(item=>item.id!==asset.id)])
          setPreview(asset.id)
        })
      }} />
    </form>
    <p className="text-sm text-muted">Pexels öffnet im Browser. Lade das gewünschte Video dort herunter und füge es hier als Datei hinzu.</p>
    <div className="flex flex-wrap gap-3 text-sm">
      <label>Stichwörter <input className="input !w-56" maxLength={1000} value={keyword}
        onChange={e=>{setKeyword(e.target.value);setShowAllFavorites(false)}} placeholder="z. B. Dienstag, Mittwoch" /></label>
      <label>Start (s) <input className="input !w-24" type="number" step=".1" value={start} onChange={e=>setStart(Number(e.target.value))} /></label>
      <label>Ende (s) <input className="input !w-24" type="number" step=".1" value={end} onChange={e=>setEnd(Number(e.target.value))} /></label>
    </div>
    {preview && <div className="rounded border border-raised p-2">
      {preview.startsWith('video-') ? <video key={preview} aria-label="Cutscene-Vorschau"
        src={`${API_BASE}/cutscenes/assets/${preview}/preview`} className="max-h-64 w-full rounded bg-black"
        controls muted autoPlay playsInline onError={()=>setNote('Diese Videovorschau konnte nicht geladen werden.')} />
        : <img src={`${API_BASE}/cutscenes/assets/${preview}/preview`} className="max-h-64 rounded" alt="Cutscene-Vorschau"
          onError={()=>setNote('Diese Bildvorschau konnte nicht geladen werden.')} />}
      {previewAsset && <button type="button" className="btn-ghost" disabled={busy || !canInsert}
        onClick={()=>insert(previewAsset)}>Diese Cutscene einfügen</button>}
    </div>}
    {favorites.length>0 && <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Gemerkte Cutscenes</h3>
        <button type="button" className="btn-ghost" onClick={()=>setShowAllFavorites(!showAllFavorites)}>
          {showAllFavorites ? 'Nur passende' : 'Alle anzeigen'}
        </button>
      </div>
      {shownFavorites.length>0
        ? <ul className="grid gap-2 sm:grid-cols-2" aria-label="Gemerkte Cutscenes">{cards(shownFavorites)}</ul>
        : <p className="text-sm text-muted">Keine gemerkte Cutscene zu den gewählten Stichwörtern oder zum Transkript.</p>}
    </div>}
    {shownUploads.length>0 && <div className="space-y-1">
      <h3 className="text-sm font-semibold">Geladene Videos</h3>
      <ul className="grid gap-2 sm:grid-cols-2" aria-label="Geladene Videos">{cards(shownUploads)}</ul>
    </div>}
    {shownResults.length>0 && <ul className="grid gap-2 sm:grid-cols-2" aria-label="Pixabay-Suchergebnisse">{cards(shownResults)}</ul>}
    {scenes.length>0 && <ul aria-label="Eingefügte Cutscenes" className="space-y-2 border-t border-raised pt-2">
      {scenes.map((scene,i)=>{
        const sceneTags = tags(scene.keyword ?? '')
        const saved = sceneTags.length>0 && sceneTags.every(word=>favorites.some(asset=>
          asset.id===scene.id && tag(asset.keyword || '')===tag(word)))
        return <li key={i} className="flex flex-wrap gap-2 items-center text-sm">
        <button type="button" className="btn-ghost" title={`Im Clip zu ${scene.start.toLocaleString()} s springen`}
          onClick={()=>onSeekScene(scene.start)}>{scene.query || credits[scene.id]?.author || scene.id}</button>
        <label>Stichwörter <input className="input !w-56" maxLength={1000} value={scene.keyword ?? ''} placeholder="Mit Komma trennen"
          onChange={e=>change(i,{keyword:e.target.value})} /></label>
        <button type="button" className="btn-ghost" disabled={busy || saved}
          aria-pressed={saved} onClick={()=>{
            if (!sceneTags.length) {setNote('Trage zuerst ein Stichwort für diese Cutscene ein.');return}
            void work(async()=>setFavorites(await call<Asset[]>('/cutscenes/favorites',{
              id:scene.id,keyword:scene.keyword,query:scene.query
            })))
          }}>{saved ? 'Gemerkt' : 'Merken'}</button>
        {credits[scene.id]?.page && <a className="text-xs underline" href={credits[scene.id].page} target="_blank" rel="noreferrer">{credits[scene.id].author} · {credits[scene.id].provider}</a>}
        <label>Start <input className="input !w-20" type="number" step=".1" min={0} max={scene.end-.2} value={scene.start}
          onChange={e=>change(i,{start:Math.max(0,Math.min(scene.end-.2,Number(e.target.value)))})} /></label>
        <label>Ende <input className="input !w-20" type="number" step=".1" min={scene.start+.2} max={Math.min(scene.start+8,duration)} value={scene.end}
          onChange={e=>change(i,{end:Math.max(scene.start+.2,Math.min(scene.start+8,duration,Number(e.target.value)))})} /></label>
        <button type="button" className="btn-ghost" onClick={()=>onChange(scenes.filter((_,n)=>n!==i))}>Entfernen</button>
      </li>})}
    </ul>}
    {busy && <p role="status" className="text-sm">Wird geladen …</p>}
    {note && <p role="status" className="text-sm">{note}</p>}
  </section>
}
