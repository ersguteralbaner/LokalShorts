import { t } from '../lib/i18n'
import { useEffect, useMemo, useRef, useState } from 'react'
import NoClipsExplanation from '../components/NoClipsExplanation'
import ClipDirectionNote from '../components/ClipDirectionNote'
import PluginStepsNote from '../components/PluginStepsNote'
import SportsNote from '../components/SportsNote'
import ClipCard from '../components/ClipCard'
import ClipEditor from '../components/ClipEditor'
import EditorView from '../components/EditorModal'
import ProcessingBar from '../components/ProcessingBar'
import PublishAllDialog from '../components/PublishAllDialog'
import ScheduleView from '../components/ScheduleView'
import { api } from '../lib/api'
import type { Provider } from '../lib/uploadpost'
import { getExportFolder } from '../lib/exportFolder'
import { useEvents } from '../lib/useEvents'
import { useJobWatch } from '../lib/useJobWatch'
import type { StudioTarget } from '../App'
import type { Clip, ClipSendState, StudioEvent, Video } from '../lib/types'

const YT_CARD_STATUS: Record<Exclude<ClipSendState, 'open'>, {label: string; style: string}> = {
  staged: {label: 'Zum Upload bereit in YT Manager', style: 'bg-cyan-500/15 border-cyan-500/50 text-cyan-300'},
  rendering: {label: 'Wird für YT Manager gerendert', style: 'bg-amber-500/15 border-amber-500/50 text-amber-300'},
  uploading: {label: 'YouTube-Upload läuft / wartet', style: 'bg-amber-500/15 border-amber-500/50 text-amber-300'},
  scheduled: {label: 'Auf YouTube eingeplant', style: 'bg-emerald-500/15 border-emerald-500/50 text-emerald-300'},
  sent: {label: 'An YouTube übergeben', style: 'bg-emerald-500/15 border-emerald-500/50 text-emerald-300'},
  check: {label: 'YouTube-Status prüfen', style: 'bg-amber-500/15 border-amber-500/50 text-amber-300'}
}

/** Browse and edit the clips of processed videos. New videos are started from
 *  the Dashboard; clicking a clip there navigates here with it selected. */
export default function ClipStudio({
  target,
  onTargetConsumed
}: {
  target: StudioTarget | null
  onTargetConsumed: () => void
}): JSX.Element {
  const [videos, setVideos] = useState<Video[]>([])
  const [activeVideo, setActiveVideo] = useState<string | null>(null)
  const [clips, setClips] = useState<Clip[]>([])
  const [selectedClip, setSelectedClip] = useState<number | null>(null)
  // One clip published on its own. The same dialog as Publish all,
  // handed a list of one, so the platform picker and the daily budget
  // do not need a second implementation.
  const [publishOne, setPublishOne] = useState<Clip | null>(null)
  const [showSchedule, setShowSchedule] = useState(false)
  const [editingClipId, setEditingClipId] = useState<number | null>(null)
  const [videoSearch, setVideoSearch] = useState('')
  // Publishing is only offered once Upload-Post is switched on AND a key
  // is stored — the same rule the editor tab follows.
  const [publishReady, setPublishReady] = useState(false)
  // Which provider a batch goes through. WoopSocial when it is set up.
  const [publishProvider, setPublishProvider] = useState<Provider>('woopsocial')
  const [publishing, setPublishing] = useState(false)
  const [clipType, setClipType] = useState<'all' | 'shorts' | 'longform'>('all')
  const [exportingAll, setExportingAll] = useState(false)
  const [exportNotice, setExportNotice] = useState<string | null>(null)
  const [hideSent, setHideSent] = useState(false)
  const [sendBusy, setSendBusy] = useState(false)
  const [deletingVideo, setDeletingVideo] = useState<string | null>(null)
  const [deletingAll, setDeletingAll] = useState(false)
  const [sendNotice, setSendNotice] = useState('')
  const sendClips = async (ids: number[]): Promise<void> => {
    setSendBusy(true); setSendNotice('')
    try {
      const r = await api.sendAdd(ids)
      setSendNotice(`${r.added.length} Clip(s) an YT Manager übergeben. ${r.skipped.map(x => x.reason).join(' ')}`)
      if (activeVideo) await refreshClips(activeVideo)
    } catch (e) { setSendNotice(String(e)) }
    finally { setSendBusy(false) }
  }
  const pendingClip = useRef<number | null>(null)
  // A re-rendered clip's old id and its new one (clip_replaced, below).
  const moved = useRef(new Map<number, number>())
  const lastEventAt = useRef(Date.now())
  // Only while something is in flight, so an idle page never polls.
  const busy = videos.some((v) => v.status !== 'done' && v.status !== 'failed')

  const refreshVideos = async (): Promise<void> => {
    try {
      const v = await api.videos()
      setVideos(v)
      if (!activeVideo && !target && v.length > 0) setActiveVideo(v[0].video_id)
    } catch {
      /* backend starting up */
    }
  }

  const deleteAllMedia = async (): Promise<void> => {
    if (deletingAll || deletingVideo !== null) return
    const answer = window.prompt('ACHTUNG: Alle nicht benötigten lokalen Clips und Rohvideos (auch Live-TS-Aufnahmen), Transkripte, Vorschauen und zugehörigen lokalen YT-Wartelisteneinträge werden endgültig gelöscht. Laufende und wartende Aufträge samt benötigten Dateien werden übersprungen. Dateien außerhalb der App-Medienordner, Konten und bereits veröffentlichte Videos bleiben erhalten.\n\nZum Bestätigen LÖSCHEN eingeben:')
    if (answer !== 'LÖSCHEN') return
    setDeletingAll(true)
    try {
      const result = await api.deleteAllMedia()
      const remaining = await api.videos()
      setVideos(remaining)
      setClips([]); setSelectedClip(null)
      setEditingClipId(null); setPublishOne(null); setOpenCreator(null)
      pendingClip.current = null; moved.current.clear(); setVideoSearch('')
      const next = remaining.some(v => v.video_id === activeVideo) ? activeVideo : remaining[0]?.video_id ?? null
      setActiveVideo(next)
      if (next) await refreshClips(next)
      const details = result.skipped.slice(0, 5).map(v => `${v.video_id}: ${v.reason}`).join('\n')
      window.alert(`${result.videos_deleted} Videos, ${result.clips_deleted} Clips und ${result.files_deleted} lokale Dateien gelöscht.\n${result.videos_skipped} Videos und ${result.clips_skipped} Clips übersprungen.${result.files_skipped ? `\n${result.files_skipped} weitere Dateien/Ordner geschützt oder nicht löschbar.` : ''}${result.orphan_cleanup_deferred ? '\nNicht eindeutig zuordenbare Restdateien bleiben vorsichtshalber erhalten.' : ''}${details ? '\n\n'+details : ''}`)
    } catch (e) {
      window.alert(`Löschen fehlgeschlagen: ${e instanceof Error ? e.message : String(e)}`)
      await refreshVideos()
      if (activeVideo) await refreshClips(activeVideo)
    } finally { setDeletingAll(false) }
  }

  const deleteVideo = async (video: Video): Promise<void> => {
    if (deletingVideo !== null || deletingAll) return
    if (!window.confirm(`„${video.title || video.video_id}“ endgültig löschen?\n\nDas Rohmaterial (auch die ursprüngliche Live-Aufnahme), die zugehörigen Clips und lokalen Videodaten werden gelöscht. Bereits exportierte oder veröffentlichte Videos bleiben erhalten.`)) return
    setDeletingVideo(video.video_id)
    try {
      await api.deleteVideo(video.video_id)
      setVideos(cur => cur.filter(v => v.video_id !== video.video_id))
      if (activeVideo === video.video_id) {
        setClips([])
        setSelectedClip(null)
        setEditingClipId(null)
        setPublishOne(null)
        pendingClip.current = null
        setActiveVideo(videos.find(v => v.video_id !== video.video_id)?.video_id ?? null)
      }
      setOpenCreator(null)
    } catch (e) {
      window.alert(`Video konnte nicht gelöscht werden: ${e instanceof Error ? e.message : String(e)}`)
    } finally { setDeletingVideo(null) }
  }

  const deleteClip = async (clipId: number): Promise<void> => {
    if (deletingAll) return
    try {
      await api.deleteClip(clipId)
      if (selectedClip === clipId) setSelectedClip(null)
      setClips((cur) => cur.filter((c) => c.id !== clipId)) // drop it immediately
    } catch (e) {
      window.alert(`Could not delete: ${e instanceof Error ? e.message : String(e)}`)
    }
  }

  // The star on a card: mark or unmark a clip as exported by hand.
  const toggleExported = async (clip: Clip): Promise<void> => {
    try {
      const updated = await api.patchClip(clip.id, { exported: !clip.exported_at })
      setClips((cur) => cur.map((c) => (c.id === updated.id ? updated : c)))
    } catch (e) {
      window.alert(`Could not update: ${e instanceof Error ? e.message : String(e)}`)
    }
  }

  const refreshClips = async (videoId: string): Promise<void> => {
    try {
      const c = await api.clips(videoId)
      setClips(c)
      // A re-rendered clip (clip_replaced, below): the open editor and the
      // selected card move to its new id with the list that has it, in the
      // same update. Every refresh does it, as the job's own 'done' can
      // bring that list before the one clip_replaced asked for; moved by
      // that one alone, the editor looked for its clip by the old id in
      // the new list and closed until it came.
      const follow = (id: number | null): number | null => {
        const to = id === null ? undefined : moved.current.get(id)
        return to !== undefined && c.some((x) => x.id === to) ? to : id
      }
      setEditingClipId(follow)
      setSelectedClip(follow)
      if (pendingClip.current !== null) {
        if (c.some((x) => x.id === pendingClip.current)) setSelectedClip(pendingClip.current)
        pendingClip.current = null
      }
    } catch {
      setClips([])
    }
  }

  useEffect(() => {
    // Either provider makes batch publishing available.
    Promise.allSettled([api.woopSocialStatus(), api.uploadPostStatus()]).then(
      ([woop, up]) => {
        const wsReady =
          woop.status === 'fulfilled' && Boolean(woop.value.enabled && woop.value.has_key)
        const upReady =
          up.status === 'fulfilled' && Boolean(up.value.enabled && up.value.has_key)
        setPublishReady(wsReady || upReady)
        setPublishProvider(wsReady ? 'woopsocial' : 'uploadpost')
      }
    )
  }, [])

  useEffect(() => {
    refreshVideos()
  }, [])

  // Navigated here from a Dashboard clip link: jump to that video + clip.
  useEffect(() => {
    if (!target) return
    pendingClip.current = target.clipId ?? null
    setActiveVideo(target.videoId)
    onTargetConsumed()
  }, [target])

  useEffect(() => {
    if (activeVideo) refreshClips(activeVideo)
    if (pendingClip.current === null) setSelectedClip(null)
    setExportNotice(null)
  }, [activeVideo])

  useEvents((e: StudioEvent) => {
    lastEventAt.current = Date.now()
    if (e.type === 'progress' && (e.stage === 'render' || e.stage === 'done') && e.video_id) {
      refreshVideos()
      if (activeVideo === e.video_id || !activeVideo) {
        if (!activeVideo) setActiveVideo(e.video_id)
        refreshClips(e.video_id)
      }
    }
    if (e.type === 'job' && e.status === 'done' && activeVideo) refreshClips(activeVideo)
    if (e.type === 'publish' && activeVideo) void refreshClips(activeVideo)
    // A re-render puts the clip back under a new id (server/jobs.py
    // _rerender_clip). The open editor and the selected card follow it:
    // looked for by the old one, the editor lost its clip as soon as the
    // list was read again (#147). The move is noted at once: the event
    // comes ahead of the job's 'done', so whichever refresh brings the new
    // list first moves them with it (refreshClips). Moved here, before any
    // list has the new id, the editor would close until one did.
    // Live context can move the clip to a different source under the same creator.
    if (e.type === 'clip_replaced' && e.old !== undefined && e.new !== undefined && e.old_video_id === activeVideo && e.video_id && e.video_id !== activeVideo && (editingClipId === e.old || selectedClip === e.old)) {
      moved.current.set(e.old, e.new)
      pendingClip.current = e.new
      setActiveVideo(e.video_id)
      if (editingClipId === e.old) setEditingClipId(e.new)
      void refreshVideos()
      return
    }
    if (e.type === 'clip_replaced') {
      if (e.old === undefined || e.new === undefined) return
      moved.current.set(e.old, e.new)
      if (activeVideo) void refreshClips(activeVideo)
    }
  })

  // Same reason as the Dashboard: the terminal event can be dropped for a
  // client that falls behind, and this page would then keep showing the clip
  // list from before the render.
  useJobWatch({
    active: busy,
    lastEventAt,
    onSettled: () => {
      refreshVideos()
      if (activeVideo) refreshClips(activeVideo)
    }
  })

  const current = useMemo(() => clips.find((c) => c.id === selectedClip) ?? null, [clips, selectedClip])
  // The direction given with this video's job, and what came of it.
  const activeDirection = videos.find((v) => v.video_id === activeVideo)?.outcome?.intent ?? null
  // A Sports job: what the match gave.
  const activeMatch = videos.find((v) => v.video_id === activeVideo)?.outcome?.sport ?? null
  // Rate & understand: what the Marketplace plugins chosen for it did.
  const activeOutcome = videos.find((v) => v.video_id === activeVideo)?.outcome ?? null
  const editingClip = useMemo(
    () => clips.find((c) => c.id === editingClipId) ?? null,
    [clips, editingClipId]
  )

  const shownVideos = useMemo(() => {
    const q = videoSearch.trim().toLowerCase()
    if (!q) return videos
    return videos.filter(
      (v) =>
        (v.title || '').toLowerCase().includes(q) ||
        (v.channel_name || '').toLowerCase().includes(q) ||
        (v.creator_name || '').toLowerCase().includes(q)
    )
  }, [videos, videoSearch])

  // The videos by creator, so a long library reads as a short list of names.
  // A creator is the Creators page's profile, which joins one person's
  // channels across platforms; a video with no profile yet goes by its
  // channel's name. Creators in the order of their newest video, videos with
  // neither at the end.
  const creatorGroups = useMemo(() => {
    const byCreator = new Map<string, { key: string; label: string; list: typeof shownVideos }>()
    for (const v of shownVideos) {
      const channel = (v.channel_name || '').trim()
      const key = v.creator_id != null ? `creator:${v.creator_id}` : channel ? `channel:${channel}` : ''
      const label = (v.creator_name || '').trim() || channel || 'Other videos'
      const group = byCreator.get(key) ?? { key, label, list: [] }
      group.list.push(v)
      byCreator.set(key, group)
    }
    return [...byCreator.values()].sort((a, b) => Number(a.key === '') - Number(b.key === ''))
  }, [shownVideos])
  // The creator whose list of videos is open, if any; a click elsewhere closes it.
  const [openCreator, setOpenCreator] = useState<string | null>(null)
  const creatorsRow = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (openCreator === null) return
    const away = (e: MouseEvent): void => {
      if (creatorsRow.current && !creatorsRow.current.contains(e.target as Node)) setOpenCreator(null)
    }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [openCreator])

  useEffect(() => {
    if (!activeVideo) return
    let alive = true
    const timer = setInterval(() => { api.clips(activeVideo).then(rows => {
      if (alive) setClips(cur => cur.map(c => ({...c, send_state: rows.find(r => r.id === c.id)?.send_state ?? c.send_state})))
    }).catch(() => {}) }, 5000)
    return () => { alive = false; clearInterval(timer) }
  }, [activeVideo])
  const shownClips = useMemo(
    () =>
      clips.filter(c => !hideSent || !['sent','scheduled','uploading','check'].includes(c.send_state ?? 'open')).filter((c) =>
        clipType === 'all'
          ? true
          : clipType === 'longform'
            ? !!c.render_opts?.profile
            : !c.render_opts?.profile
      ),
    [clips, clipType, hideSent]
  )
  const toSend = shownClips.filter(c => !!c.path && (!c.send_state || c.send_state === 'open'))
  const toExport = useMemo(() => shownClips.filter((c) => !c.exported_at), [shownClips])

  // Every clip under the current format filter that isn't starred yet, into
  // the same folder single exports use. Exporting stars them.
  const exportAll = async (): Promise<void> => {
    if (toExport.length === 0) return
    const folder = await getExportFolder()
    const skipped = shownClips.length - toExport.length
    setExportingAll(true)
    setExportNotice(null)
    try {
      const res = await api.exportBatch(
        toExport.map((c) => c.id),
        folder
      )
      const n = res.exported.length
      const missing = toExport.length - n
      setExportNotice(
        `Exported ${n} clip${n === 1 ? '' : 's'} to ${folder}.` +
          (skipped > 0 ? ` Skipped ${skipped} already starred as exported.` : '') +
          (missing > 0 ? ` ${missing} had no video file to copy.` : '')
      )
      if (activeVideo) await refreshClips(activeVideo)
    } catch (e) {
      setExportNotice(`Export failed: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setExportingAll(false)
    }
  }

  if (editingClip) {
    return (
      <div className="p-6">
        <EditorView
          clip={editingClip}
          onClose={() => setEditingClipId(null)}
          onChanged={() => activeVideo && refreshClips(activeVideo)}
        />
      </div>
    )
  }

  return (
    <div className="p-6 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl font-bold">Clip Editor</h2>
        <button type="button" className="px-3 py-2 rounded-lg text-sm border border-red-500/40 text-red-400 hover:bg-red-500/10 disabled:opacity-40"
          disabled={deletingAll || deletingVideo !== null || exportingAll || publishing || sendBusy}
          onClick={() => void deleteAllMedia()}>
          {deletingAll ? 'Wird gelöscht …' : 'Alle Clips und Rohvideos löschen'}
        </button>
      </div>

      <ProcessingBar />

      {videos.length === 0 ? (
        <div className="card text-muted text-sm">
          No videos yet — head to the <span className="text-accent">Dashboard</span> and paste a
          link to make clips.
        </div>
      ) : (
        <input
          type="search"
          className="input !w-72"
          placeholder={t("Search your videos or channels…")}
          aria-label={t("Search processed videos by title or channel")}
          value={videoSearch}
          onChange={(e) => setVideoSearch(e.target.value)}
        />
      )}

      {shownVideos.length > 0 && (
        <div ref={creatorsRow} className="flex gap-2 flex-wrap">
          {creatorGroups.map(({ key, label, list }) => {
            const open = openCreator === key
            const current = list.some((v) => v.video_id === activeVideo)
            return (
              <div key={key || '(none)'} className="relative">
                <button
                  type="button"
                  aria-haspopup="listbox"
                  aria-expanded={open}
                  onClick={() => setOpenCreator(open ? null : key)}
                  className={`px-3 py-1.5 rounded-lg text-sm max-w-64 truncate ${
                    current ? 'bg-accent/15 text-accent' : 'bg-raised text-muted hover:text-ink'
                  }`}
                >
                  {label} ({list.length}) {open ? '▾' : '▸'}
                </button>
                {open && (
                  <ul
                    role="listbox"
                    aria-label={label}
                    className="absolute z-40 mt-1 left-0 min-w-64 max-w-96 max-h-80 overflow-y-auto rounded-lg bg-surface border border-raised shadow-xl p-1"
                  >
                    {list.map((v) => (
                      <li key={v.video_id} className="flex items-center gap-1">
                        <button
                          type="button"
                          role="option"
                          aria-selected={activeVideo === v.video_id}
                          title={v.title || v.video_id}
                          onClick={() => {
                            setActiveVideo(v.video_id)
                            setOpenCreator(null)
                          }}
                          className={`min-w-0 flex-1 text-left px-3 py-2 rounded-md text-sm truncate hover:bg-raised ${
                            activeVideo === v.video_id ? 'text-accent' : 'text-ink'
                          }`}
                        >
                          {v.title || v.video_id}
                        </button>
                        <button
                          type="button"
                          title="Video und Rohmaterial endgültig löschen"
                          aria-label={`Video löschen: ${v.title || v.video_id}`}
                          disabled={deletingVideo !== null || deletingAll}
                          className="shrink-0 w-7 h-7 rounded text-muted hover:text-red-400 hover:bg-red-500/10 disabled:opacity-40"
                          onClick={(e) => { e.stopPropagation(); void deleteVideo(v) }}
                        >{deletingVideo === v.video_id ? '…' : '×'}</button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )
          })}
        </div>
      )}

      {videos.length > 0 && (
        <div className="grid grid-cols-1 xl:grid-cols-5 gap-5 items-start">
          <div className="xl:col-span-3 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex gap-1.5" role="group" aria-label={t("Filter clips by format")}>
                {(
                  [
                    ['all', 'All'],
                    ['shorts', '📱 Shorts'],
                    ['longform', '▭ Longform']
                  ] as const
                ).map(([value, label]) => (
                  <button
                    key={value}
                    onClick={() => setClipType(value)}
                    className={`px-2.5 py-1 rounded-md text-xs ${
                      clipType === value
                        ? 'bg-accent/20 text-accent font-medium'
                        : 'bg-raised text-muted hover:text-ink'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <button
                className="btn-accent !py-1 !px-3 text-xs ml-auto"
                onClick={exportAll}
                disabled={exportingAll || toExport.length === 0}
                title={
                  toExport.length === 0
                    ? 'Every clip here is already starred as exported'
                    : `Export the ${toExport.length} clip${toExport.length === 1 ? '' : 's'} here that are not starred yet`
                }
              >
                {exportingAll ? 'Exporting…' : `Export all (${toExport.length})`}
              </button>
              <button className="btn-ghost !py-1 !px-3 text-xs" disabled={sendBusy || !toSend.length} onClick={() => void sendClips(toSend.map(c => c.id))}>Alle offenen an YT Manager ({toSend.length})</button>
              <label className="text-xs flex gap-1 items-center"><input type="checkbox" checked={hideSent} onChange={e=>setHideSent(e.target.checked)}/> Gesendete ausblenden</label>
              {/* Deliberately not styled as a twin of Export beside it.
                  Export writes files you can delete; this posts publicly and
                  cannot be undone, so it is quieter to look at and opens a
                  confirm rather than acting on the click. */}
              {publishReady && (
                <>
                <button
                  className="btn-ghost !py-1 !px-3 text-xs"
                  onClick={() => setPublishing(true)}
                  disabled={shownClips.length === 0}
                  title={`Publish the ${shownClips.length} clip${shownClips.length === 1 ? '' : 's'} shown here to your social accounts`}
                >
                  {`Publish all (${shownClips.length}) ↗`}
                </button>
                <button
                  className="btn-ghost !py-1 !px-3 text-xs"
                  onClick={() => setShowSchedule(true)}
                  title={t("When each scheduled post is due, and what actually posted")}
                >
                  Schedule
                </button>
                </>
              )}
            </div>
            {sendNotice && <p role="status" className="text-sm text-accent">{sendNotice}</p>}
            {exportNotice && <p className="text-sm text-accent">{exportNotice}</p>}
            {activeMatch && <SportsNote report={activeMatch} />}
            {activeDirection && <ClipDirectionNote direction={activeDirection} />}
            {activeOutcome?.steps?.length ? <PluginStepsNote outcome={activeOutcome} /> : null}
            <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
              {shownClips.map((clip) => (
                <div key={clip.id} className="min-w-0">
                <ClipCard
                  key={clip.id}
                  clip={clip}
                  selected={clip.id === selectedClip}
                  onClick={() => {
                    setSelectedClip(clip.id)
                    if (window.matchMedia('(width < 80rem)').matches) {
                      requestAnimationFrame(() => document.getElementById('selected-preview')?.scrollIntoView())
                    }
                  }}
                  onDelete={() => deleteClip(clip.id)}
                  onToggleExported={() => toggleExported(clip)}
                  onPublish={() => setPublishOne(clip)}
                />
                {!clip.send_state || clip.send_state === 'open' ? (
                  <button className="btn-ghost w-full text-xs mt-1" disabled={sendBusy || !clip.path} onClick={() => void sendClips([clip.id])}>➤ An YT Manager senden</button>
                ) : (
                  <div className={`mt-1 min-h-8 rounded-md border px-2 py-1.5 flex items-center justify-center gap-1.5 text-center text-xs font-semibold ${YT_CARD_STATUS[clip.send_state].style}`} role="status" title={YT_CARD_STATUS[clip.send_state].label}>
                    <svg aria-hidden="true" viewBox="0 0 24 24" className="w-4 h-4 shrink-0" fill="none"><rect x="1" y="4" width="22" height="16" rx="4" fill="currentColor"/><path d="M10 8l6 4-6 4z" fill="#0d1726"/></svg>
                    <span>{YT_CARD_STATUS[clip.send_state].label}</span>
                  </div>
                )}
                </div>
              ))}
              {clips.length === 0 && (
                <div className="col-span-full">
                  <NoClipsExplanation
                    outcome={videos.find((v) => v.video_id === activeVideo)?.outcome}
                  />
                </div>
              )}
            </div>
          </div>
          {/* sticky + self-start so the preview/player stays pinned while the
              clip grid scrolls; its containing block is the tall grid, giving
              it room to travel (an inner sticky can't — the cell is only as
              tall as its content). */}
          <div id="selected-preview" className="xl:col-span-2 self-start xl:sticky xl:top-6 xl:max-h-[calc(100vh-3rem)] xl:overflow-y-auto">
            {current ? (
              <ClipEditor
                clip={current}
                onChanged={() => activeVideo && refreshClips(activeVideo)}
                onOpenEditor={() => {
                  setEditingClipId(current.id)
                  document.querySelector('main')?.scrollTo(0, 0)
                }}
                onPublish={publishReady ? () => setPublishOne(current) : undefined}
              />
            ) : (
              <div className="card text-muted text-sm">Select a clip to preview and edit it.</div>
            )}
          </div>
        </div>
      )}

      {showSchedule && <ScheduleView onClose={() => setShowSchedule(false)} />}

      {publishOne && (
        <PublishAllDialog
          clips={[publishOne]}
          provider={publishProvider}
          onClose={() => {
            setPublishOne(null)
            if (activeVideo) refreshClips(activeVideo)
          }}
        />
      )}

      {publishing && (
        <PublishAllDialog
          clips={shownClips}
          provider={publishProvider}
          onClose={() => {
            setPublishing(false)
            if (activeVideo) refreshClips(activeVideo)
          }}
        />
      )}
    </div>
  )
}
