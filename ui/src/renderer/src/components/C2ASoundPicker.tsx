import { useEffect, useRef, useState } from 'react'
import type { C2ASoundId } from '../lib/types'

const SOUNDS: { id: C2ASoundId; label: string; detail: string; url: string }[] = [
  { id: 'pop', label: 'Soft Pop', detail: 'Dezenter Pop', url: new URL('../assets/c2a-sounds/pop.wav', import.meta.url).href },
  { id: 'click', label: 'Soft Click', detail: 'Kurzer, trockener Klick', url: new URL('../assets/c2a-sounds/click.wav', import.meta.url).href },
  { id: 'chime', label: 'Chime', detail: 'Sanfter Glockenton', url: new URL('../assets/c2a-sounds/chime.wav', import.meta.url).href },
  { id: 'whoosh', label: 'Whoosh', detail: 'Leises Luftgeräusch', url: new URL('../assets/c2a-sounds/whoosh.wav', import.meta.url).href },
  { id: 'bubble', label: 'Bubble', detail: 'Weicher, ansteigender Blub-Ton', url: new URL('../assets/c2a-sounds/bubble.wav', import.meta.url).href },
  { id: 'sparkle', label: 'Sparkle', detail: 'Drei helle, kurze Töne · Standard', url: new URL('../assets/c2a-sounds/sparkle.wav', import.meta.url).href }
]

export default function C2ASoundPicker({ value, volume, onChange }: {
  value: C2ASoundId; volume: number; onChange: (id: C2ASoundId) => void
}): JSX.Element {
  const audio = useRef<HTMLAudioElement | null>(null)
  const [playing, setPlaying] = useState<C2ASoundId | null>(null)
  const [error, setError] = useState('')
  useEffect(() => () => { const old = audio.current; audio.current = null; old?.pause() }, [])
  useEffect(() => { if (audio.current) audio.current.volume = Math.max(0, Math.min(1, volume)) }, [volume])

  const preview = (sound: typeof SOUNDS[number]): void => {
    const old = audio.current
    audio.current = null
    old?.pause()
    setError('')
    if (playing === sound.id) { setPlaying(null); return }
    const player = new Audio(sound.url)
    audio.current = player
    player.volume = Math.max(0, Math.min(1, volume))
    setPlaying(sound.id)
    const finish = (): void => {
      if (audio.current !== player) return
      audio.current = null
      setPlaying(null)
    }
    const fail = (): void => {
      if (audio.current !== player) return
      finish()
      setError('Hörprobe konnte nicht abgespielt werden. Bitte erneut versuchen.')
    }
    player.onended = finish
    player.onerror = fail
    void player.play().catch(fail)
  }
  return (
    <div className="space-y-2">
      <p className="font-medium text-sm">Sound auswählen</p>
      <div role="group" aria-label="C2A Sound-Auswahl" className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {SOUNDS.map(sound => (
          <div key={sound.id} className={`flex items-center gap-2 rounded-md border p-2 ${value === sound.id ? 'border-accent bg-accent/10' : 'border-raised bg-base'}`}>
            <button type="button" aria-pressed={value === sound.id} className="flex-1 min-w-0 text-left" onClick={() => onChange(sound.id)}>
              <span className="font-medium block">{value === sound.id ? '✓ ' : ''}{sound.label}</span>
              <span className="text-muted block">{sound.detail}</span>
            </button>
            <button type="button" className="bg-raised px-2 py-1 rounded hover:bg-raised/70 shrink-0" onClick={() => preview(sound)} aria-label={`${sound.label} ${playing === sound.id ? 'stoppen' : 'anhören'}`}>
              {playing === sound.id ? '■ Stopp' : '▶ Anhören'}
            </button>
          </div>
        ))}
      </div>
      {volume === 0 && <p className="text-amber-400">Lautstärke ist auf 0 % eingestellt.</p>}
      {error && <p role="alert" className="text-red-400">{error}</p>}
    </div>
  )
}
