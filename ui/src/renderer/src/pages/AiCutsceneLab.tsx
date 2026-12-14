import { useEffect, useState } from 'react'
import { API_BASE } from '../lib/api'

type Status = { online: boolean; workflow: boolean; workflow_path: string }
type Job = { id: string; state: string; seconds?: number; error?: string }
async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(API_BASE + '/ai-cutscenes' + path, body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  })
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Anfrage fehlgeschlagen')
  return data as T
}

export default function AiCutsceneLab(): JSX.Element {
  const [keyword, setKeyword] = useState('')
  const [transcript, setTranscript] = useState('')
  const [prompt, setPrompt] = useState('')
  const [status, setStatus] = useState<Status>()
  const [job, setJob] = useState<Job>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const refresh = (): void => { request<Status>('/status').then(setStatus).catch(e => setError(String(e))) }
  useEffect(refresh, [])
  useEffect(() => {
    if (!job || job.state !== 'running') return
    const id = window.setInterval(() => {
      request<Job>('/jobs/' + job.id).then(setJob).catch(e => setError(String(e)))
    }, 2000)
    return () => window.clearInterval(id)
  }, [job?.id, job?.state])
  const makePrompt = async (): Promise<void> => {
    setBusy(true); setError('')
    try {
      const result = await request<{ keyword: string; prompt: string }>('/prompt', { keyword, transcript })
      setKeyword(result.keyword); setPrompt(result.prompt)
    } catch (e) { setError(String(e)) } finally { setBusy(false) }
  }
  const generate = async (): Promise<void> => {
    setBusy(true); setError('')
    try {
      const result = await request<{ id: string }>('/generate', { prompt })
      setJob({ id: result.id, state: 'running' })
    } catch (e) { setError(String(e)) } finally { setBusy(false) }
  }
  const running = busy || job?.state === 'running'
  const field = 'w-full rounded-lg bg-raised border border-muted/30 p-3 text-ink'
  const button = 'rounded-lg bg-accent/20 text-ink px-4 py-2 disabled:opacity-40'
  const media = job?.state === 'done' ? API_BASE + '/ai-cutscenes/media/' + job.id : ''
  return <section className="p-6 space-y-4 max-w-5xl mx-auto">
    <h1 className="text-2xl font-bold">KI-Cutscenes · Beta</h1>
    <p className="text-muted">Lokaler Videotest · 3 Sekunden · HD 720 × 1280 · 9:16 · 24 FPS · ohne Ton</p>
    <div className="rounded-lg bg-surface p-4 space-y-2">
      <p>ComfyUI: {status ? (status.online ? 'Verbunden' : 'Nicht erreichbar') : 'Prüfe …'}</p>
      <p>API-Workflow: {status?.workflow ? 'Vorhanden' : 'Fehlt'}</p>
      <p className="text-sm break-all text-muted">{status?.workflow_path}</p>
      <button className={button} onClick={refresh}>Verbindung prüfen</button>
    </div>
    <label className="block">Stichwort
      <input className={field} value={keyword} onChange={e => setKeyword(e.target.value)} placeholder="Deutschland" maxLength={300} />
    </label>
    <label className="block">Transkriptausschnitt (optional)
      <textarea className={field} rows={5} value={transcript} onChange={e => setTranscript(e.target.value)} maxLength={12000} placeholder="Hier Transkript einfügen. Ohne Stichwort wählt die KI einen Begriff." />
    </label>
    <button className={button} disabled={running || !(keyword.trim() || transcript.trim())} onClick={() => void makePrompt()}>KI-Prompt erstellen / erneuern</button>
    <label className="block">Videoprompt (bearbeitbar)
      <textarea className={field} rows={6} value={prompt} onChange={e => setPrompt(e.target.value)} maxLength={4000} />
    </label>
    <button className={button} disabled={running || !prompt.trim() || !status?.online || !status.workflow} onClick={() => void generate()}>Video generieren</button>
    {busy && <p>KI-Anfrage läuft …</p>}
    {job?.state === 'running' && <p>Video wird lokal generiert …</p>}
    {(error || job?.error) && <p role="alert" className="text-red-400">{error || job?.error}</p>}
    {media && <div className="space-y-2">
      <video src={media} controls playsInline className="max-h-[65vh] max-w-full rounded-lg" />
      <p>Generierungsdauer: {job?.seconds} Sekunden</p>
      <a className="text-accent" href={media} download="cutscene.mp4">MP4 herunterladen</a>
    </div>}
  </section>
}
