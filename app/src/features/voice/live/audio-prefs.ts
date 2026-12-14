import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'

/**
 * How Live takes sound in and answers a car's controls, per browser (Settings › Voice › Live › In the car):
 * - `mic`: which microphone Live listens on: the browser's default, the phone's own, or a Bluetooth one
 *   (a car's hands-free, a headset). Picked from the devices the browser lists (`mic.ts`).
 * - `processing`: the browser's voice processing (echo cancellation, noise suppression, auto gain). On, as
 *   always before; off, Chrome on Android need not put the phone in call mode, so a car may stay on media.
 * - `nextTrack`: what a car's ⏭ does while Live and Read aloud are on: Read all, or Live's send.
 * - `callAudio`: `on`: while Live is on, Read aloud and the cues play through the call path (WebRTC,
 *   `call-audio.ts`) and the microphone stays open while it speaks, so a phone stays in hands-free mode
 *   throughout; `off`: the microphone let go while it speaks, and what it says played as media (a loop and
 *   the media session hold the car's buttons, `car-media.ts`); `auto` (the default): `on` on a phone OS
 *   (Android or iOS, any screen, `phoneOS`), `off` elsewhere: a computer, or a car's own browser, whose media
 *   buttons need the media path.
 */
export type CallAudioSetting = 'auto' | 'on' | 'off'
export type MicSource = 'default' | 'phone' | 'bluetooth'
export type NextTrack = 'read' | 'send'

interface LiveAudioPrefs {
  mic: MicSource
  processing: boolean
  nextTrack: NextTrack
  callAudio: CallAudioSetting
  setMic: (mic: MicSource) => void
  setProcessing: (on: boolean) => void
  setNextTrack: (next: NextTrack) => void
  setCallAudio: (setting: CallAudioSetting) => void
}

export const useLiveAudio = create<LiveAudioPrefs>()(
  persist(
    (set) => ({
      mic: 'default',
      processing: true,
      nextTrack: 'read',
      callAudio: 'auto',
      setMic: (mic) => set({ mic }),
      setProcessing: (processing) => set({ processing }),
      setNextTrack: (nextTrack) => set({ nextTrack }),
      setCallAudio: (callAudio) => set({ callAudio }),
    }),
    {
      name: 'muxtower.live.audio',
      version: 2,
      // Version 1 kept a yes/no, on unless turned off: on (the default, rarely chosen) is auto now, off stays off.
      migrate: (kept, version) => {
        const was = (kept ?? {}) as Record<string, unknown>
        return version < 2 ? { ...was, callAudio: was.callAudio === false ? 'off' : 'auto' } : was
      },
      merge: mergeWithDefaults,
      partialize: (s) => ({ mic: s.mic, processing: s.processing, nextTrack: s.nextTrack, callAudio: s.callAudio }),
    },
  ),
)
