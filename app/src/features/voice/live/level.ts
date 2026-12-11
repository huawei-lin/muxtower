import type { LevelSource } from '@/lib/wave-motion'

/** A level older than this is no level: the VAD stopped handing frames over (paused, Read aloud speaking,
 *  Live off), so the wave goes flat by itself. Its frames come every ~32 ms. */
export const STALE_MS = 150

let value = 0
let at = -Infinity
const listeners = new Set<() => void>()

/** The microphone's loudness (RMS of the VAD's last frame), for Live's wave: read when a frame is drawn,
 *  never through React state, so the chip does not render at the VAD's frame rate. */
export const micLevel: LevelSource = {
  read: (now) => (now - at > STALE_MS ? 0 : value),
  subscribe(listener) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
  },
}

/** A frame's level, as the VAD hands it over (the same stream it listens to: no second microphone). */
export function publishLevel(level: number, now = performance.now()) {
  value = level
  at = now
  for (const listener of listeners) listener()
}
