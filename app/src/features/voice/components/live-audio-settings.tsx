import { ink } from '@/components/ui/intents'
import { useAudioStatus, type AudioStatus } from '../live/status'
import { useCallRoute } from '../live/call-audio'

/** What Live's audio is doing now, updated as it changes. */
export function LiveAudioNow() {
  const status = useAudioStatus()
  const call = useCallRoute((s) => s.open)
  return (
    <p role="status" aria-label="Live audio now" className={ink.meta}>
      {nowLine(status, call)}
    </p>
  )
}

export function nowLine(s: AudioStatus, call = false): string {
  const held = s.handlers ? `media controls held${s.loop === 'blocked' ? ' (the silent loop was blocked)' : ''}` : 'media controls not held'
  if (!s.input) return `Now: Live is off · ${held}`
  const processing = s.processing === null ? 'voice processing unknown' : `voice processing ${s.processing ? 'on' : 'off'}`
  const route = call ? 'read-aloud through the call audio' : 'read-aloud as media'
  return `Now: ${s.input}${s.note ? ` (${s.note})` : ''} · ${processing} · ${route} · ${held}`
}
