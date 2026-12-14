import { useEffect, useRef, useState } from 'react'
import { API_BASE } from '../lib/api'
import type { BackgroundMusic } from '../lib/types'

interface Track {
  id: string
  title: string
  artist: string
  preview: string
  page: string
  license: string
  license_url: string
  credit: string
}

interface Suggestions {
  mood: string
  theme: string
  generated: boolean
  tracks: Track[]
  terms?: string[]
}

type Provider = 'pixabay' | 'openverse'
const AUTO_LABEL = 'KI analysiert die Stimmung …'
const PROVIDER_KEY = 'lokalshorts-soundtrack-provider'
const pixabaySearch = (query: string): string => query.trim()
  ? `https://pixabay.com/music/search/${encodeURIComponent(query.trim())}/`
  : 'https://pixabay.com/music/'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API_BASE + path, init)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : `HTTP ${response.status}`)
  }
  return response.json() as Promise<T>
}

export default function SoundtrackPanel({ active, clipId, music, onChange }: {
  active: boolean
  clipId: number
  music: BackgroundMusic | null
  onChange: (music: BackgroundMusic | null) => void
}): JSX.Element {
  const [query, setQuery] = useState('')
  const [provider, setProvider] = useState<Provider>(() =>
    localStorage.getItem(PROVIDER_KEY) === 'openverse' ? 'openverse' : 'pixabay')
  const [terms, setTerms] = useState<string[]>([])
  const [tracks, setTracks] = useState<Track[]>([])
  const [mood, setMood] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const [playing, setPlaying] = useState<Track>()
  const [previewLoading, setPreviewLoading] = useState(false)
  const [searched, setSearched] = useState(false)
  const automatic = useRef(false)
  const requestId = useRef(0)
  const fileInput = useRef<HTMLInputElement>(null)
  const latest = useRef({ music, onChange })
  latest.current = { music, onChange }

  const busyWithSelection = !!busy && busy !== AUTO_LABEL
  const run = async (label: string, action: (current: () => boolean) => Promise<void>): Promise<void> => {
    const id = ++requestId.current
    const current = (): boolean => requestId.current === id
    setBusy(label)
    setError('')
    try { await action(current) }
    catch (err) { if (current()) setError(err instanceof Error ? err.message : String(err)) }
    finally { if (current()) setBusy('') }
  }

  const suggest = (source = provider): void => {
    setPlaying(undefined)
    void run(AUTO_LABEL, async (current) => {
      const result = await request<Suggestions>(
        `/clips/${clipId}/soundtrack/suggestions?provider=${source}`, { method: 'POST' })
      if (!current()) return
      setTracks(result.tracks)
      setTerms(result.terms ?? [])
      setMood(result.generated
        ? [result.mood, result.theme].filter(Boolean).join(' · ')
        : 'Neutrale Vorschläge · KI-Stimmung konnte nicht bestimmt werden')
      setSearched(true)
    })
  }

  useEffect(() => {
    if (!active) {
      setPlaying(undefined)
      return
    }
    if (!automatic.current) {
      automatic.current = true
      suggest()
    }
  }, [active])

  const select = (track: Omit<BackgroundMusic, 'volume' | 'duck'>): void => {
    const current = latest.current
    current.onChange({ ...track, volume: current.music?.volume ?? 0.18, duck: current.music?.duck ?? true })
    setPlaying(undefined)
    setCopied(false)
  }

  return <section hidden={!active} className="space-y-3 rounded-lg border border-raised p-3 text-xs">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-semibold">Hintergrundmusik</h3>
      <label className="flex items-center gap-2">
        Musikquelle
        <select className="input !w-auto" value={provider} disabled={busyWithSelection} onChange={(event) => {
          const next = event.target.value as Provider
          setProvider(next)
          localStorage.setItem(PROVIDER_KEY, next)
          setTerms([])
          setTracks([])
          setMood('')
          setSearched(false)
          suggest(next)
        }}>
          <option value="pixabay">Pixabay</option>
          <option value="openverse">Openverse</option>
        </select>
      </label>
      <button type="button" className="btn-ghost" disabled={!!busy} onClick={() => suggest()}>KI-Vorschläge</button>
    </div>
    <form className="flex flex-wrap items-center gap-2" onSubmit={(event) => {
      event.preventDefault()
      if (provider === 'pixabay') {
        window.open(pixabaySearch(query.trim() || terms[0] || ''), '_blank', 'noopener,noreferrer')
        return
      }
      if (busyWithSelection || !query.trim()) return
      setPlaying(undefined)
      void run('Suche Musik …', async (current) => {
        const results = await request<Track[]>(`/soundtrack/search?query=${encodeURIComponent(query.trim())}`)
        if (!current()) return
        setTracks(results)
        setMood('')
        setSearched(true)
      })
    }}>
      <input className="input !w-auto grow" aria-label="Musik-Suchbegriff" maxLength={100}
        placeholder="Stimmung, Genre oder Musiktitel" value={query} onChange={(event) => setQuery(event.target.value)} />
      <button type="submit" className="btn-ghost" disabled={busyWithSelection || (provider === 'openverse' && !query.trim())}>
        {provider === 'pixabay' ? 'Auf Pixabay suchen' : 'Musik suchen'}
      </button>
      <button type="button" className="btn-ghost" disabled={busyWithSelection} onClick={() => fileInput.current?.click()}>
        Eigene Audiodatei laden
      </button>
      <input type="file" ref={fileInput} hidden accept="audio/*,.m4a,.flac,.opus,.aiff,.webm" onChange={(event) => {
        const file = event.target.files?.[0]
        event.target.value = ''
        if (!file) return
        void run('Audiodatei wird importiert …', async () => {
          select(await request<Omit<BackgroundMusic, 'volume' | 'duck'>>(
            `/soundtrack/upload?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file }))
        })
      }} />
    </form>

    {busy && <p role="status">{busy}</p>}
    {error && <p role="alert" className="text-red-300">{error}</p>}
    {mood && <p className="text-muted">{mood}</p>}
    {provider === 'pixabay' && <>
      {terms.length > 0 && <ul aria-label="Pixabay-Suchvorschläge" className="flex flex-wrap gap-2">
        {terms.map((term) => <li key={term}><a className="btn-ghost inline-block" href={pixabaySearch(term)}
          target="_blank" rel="noreferrer">{term}</a></li>)}
      </ul>}
      <p className="text-muted">Titel bei Pixabay anhören und herunterladen. Anschließend hier als Audiodatei laden.</p>
    </>}
    {provider === 'openverse' && searched && !busy && tracks.length === 0 && <p className="text-muted">Keine passenden Titel gefunden.</p>}
    {provider === 'openverse' && tracks.length > 0 && <ul aria-label="Musikvorschläge" className="divide-y divide-raised">
      {tracks.map((track) => <li className="flex flex-wrap items-center gap-2 py-2" key={track.id}>
        <div className="min-w-32 flex-1">
          <a className="font-medium underline" href={track.page} target="_blank" rel="noreferrer">{track.title}</a>
          <div className="text-muted">
            {[track.artist, 'Openverse'].filter(Boolean).join(' · ')} ·{' '}
            <a className="underline" href={track.license_url} target="_blank" rel="noreferrer">{track.license}</a>
          </div>
        </div>
        <button type="button" className="btn-ghost" onClick={() => {
          const next = playing?.id === track.id ? undefined : track
          setError('')
          setPreviewLoading(!!next)
          setPlaying(next)
        }}>
          {playing?.id === track.id ? 'Stopp' : 'Anhören'}
        </button>
        <button type="button" className="btn-ghost" disabled={!!busy || music?.id === track.id} onClick={() => {
          void run('Musiktitel wird geladen …', async () => {
            const { preview: _preview, ...selected } = await request<Track & { path: string }>(
              `/soundtrack/tracks/${track.id}`, { method: 'POST' })
            select(selected)
          })
        }}>{music?.id === track.id ? 'Ausgewählt' : 'Übernehmen'}</button>
      </li>)}
    </ul>}
    {active && playing && <>
      {previewLoading && <p role="status">Hörprobe wird geladen …</p>}
      <audio key={playing.id} controls autoPlay preload="auto" className="w-full" aria-label={playing.title}
        src={`${API_BASE}/soundtrack/tracks/${playing.id}/preview`}
        onLoadedData={() => setPreviewLoading(false)}
        onError={() => {
          setPreviewLoading(false)
          setError('Die Hörprobe konnte nicht geladen werden. Wähle einen anderen Titel oder versuche es erneut.')
          setPlaying(undefined)
        }} />
    </>}

    {music && <div className="space-y-2 border-t border-raised pt-3">
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-medium">{music.title || music.path.split(/[\\/]/).at(-1)}</span>
        <label className="flex items-center gap-2">
          Musiklautstärke
          <input type="range" min={0} max={100} value={Math.round(music.volume * 100)}
            onChange={(event) => onChange({ ...music, volume: Number(event.target.value) / 100 })} />
          {Math.round(music.volume * 100)} %
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={music.duck} onChange={(event) => onChange({ ...music, duck: event.target.checked })} />
          Beim Sprechen absenken
        </label>
        <button type="button" className="btn-ghost" onClick={() => onChange(null)}>Entfernen</button>
      </div>
      {active && music.id && <audio controls preload="none" aria-label="Ausgewählte Musik" className="w-full"
        src={`${API_BASE}/soundtrack/assets/${music.id}/media`} />}
      {music.credit && <div className="flex flex-wrap items-center gap-2">
        <span className="text-muted">{music.credit}</span>
        <button type="button" className="btn-ghost" onClick={() => {
          if (!navigator.clipboard) {
            setError('Quellenangabe bitte aus dem Text kopieren.')
            return
          }
          void navigator.clipboard.writeText(music.credit ?? '').then(() => setCopied(true))
            .catch(() => setError('Quellenangabe bitte aus dem Text kopieren.'))
        }}>{copied ? 'Kopiert' : 'Quellenangabe kopieren'}</button>
      </div>}
    </div>}
  </section>
}
