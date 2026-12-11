import { create } from 'zustand'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import { useDaemonsStore } from '@/lib/daemons/store'
import { TOUCH_QUERY } from '@/lib/use-media-query'
import type { Command } from './commands'
import { chosenLanguages, startSpotter, type Spotter } from './kws'
import { enabledPacks } from './packs'
import { heardSummary, overlapsSpeech, quiet, readAll, setCallPlayer, stopSpeaking, TAIL_MS, useSpeech } from './speech'
import { callAudio, liveChanged, useCallRoute } from './call-audio'
import { logMedia } from './media-log'
import { play } from './play'
import { wireCarMedia } from './car-media'
import { micClosed, openMic, vadStreamOptions } from './mic'
import { publishLevel } from './level'
import { spokenListeners } from '@/lib/api/streams'
import { entryKey } from '@/features/sessions/model/facets'
import { LivePipeline, SHORT_MS, type Ask, type BoxOps, type Cue, type Heard, type Target } from './pipeline'

/**
 * Live mode: the microphone stays open and what the owner says goes into the message box of the session
 * page in front. A local voice activity detector (Silero VAD, in the browser) cuts speech at pauses of
 * about a second and drops what is not speech, too short or too quiet; only those segments are sent to the
 * daemon's speech to text, and only while listening (`LivePipeline`). No audio is kept anywhere.
 *
 * One for the whole app, so it carries on from one session page to the next: each page says it is in
 * front (`setLiveTarget`) and how its box is written to (`setLiveOps`).
 */

// The VAD's model and worklet, and ONNX Runtime's WebAssembly, from a CDN at the versions bundled
// (`live.test.ts` keeps them in step): fetched once Live is turned on, never part of the app's download.
export const VAD_VERSION = '0.0.31'
export const ORT_VERSION = '1.31.1'
const VAD_ASSETS = `https://cdn.jsdelivr.net/npm/@ricky0123/vad-web@${VAD_VERSION}/dist/`
const ORT_ASSETS = `https://cdn.jsdelivr.net/npm/onnxruntime-web@${ORT_VERSION}/dist/`

const PAUSE_MS = 1000 // the silence that ends a segment
const MIN_SPEECH_MS = 200 // shorter: a blip, dropped (a crisp "send" is ~300 ms of speech: 400 dropped it)
const MIN_LEVEL = 0.006 // RMS: quieter than this is not the owner talking to the phone
const RATE = 16000 // the VAD's audio: 16 kHz mono
const LEAD_MS = 300 // the VAD keeps this much before speech starts
const TAIL_KEPT_MS = 200 // of the silence that ended it, what is sent along
const MAX_SEGMENT_S = 110 // the daemon takes up to ~2 minutes of WAV: a longer monologue goes in parts

export type Phase = 'off' | 'starting' | 'listening' | 'paused' | 'error'

interface LiveState {
  phase: Phase
  speaking: boolean
  /** When the last speech heard ended (ms): just after, it may yet be one with a short pause in it. */
  quietSince: number
  pending: number
  /** A command heard on its own, waiting for the words before it to land. */
  then: Command | null
  error: string | null
  /** The on-device voice commands: loading (with download progress, bytes), ready, or off (failed). */
  commands: { state: 'loading' | 'ready' | 'off'; received?: number; total?: number; note?: string }
  /** What became of the last thing heard, and when (ms): shown in the status row for a moment. */
  heard: { event: Heard; at: number } | null
}

export const useLive = create<LiveState>(() => ({
  phase: 'off',
  speaking: false,
  quietSince: 0,
  pending: 0,
  then: null,
  error: null,
  commands: { state: 'off' },
  heard: null,
}))

const heard = (event: Heard) => useLive.setState({ heard: { event, at: Date.now() } })

let target: Target | null = null
let ops: BoxOps | null = null
let vad: { start: () => Promise<void>; pause: () => Promise<void>; destroy: () => Promise<void> } | null = null
let wakeLock: { release: () => Promise<void> } | null = null
let spotter: Spotter | null = null

/** The session page in front (null when none is): a segment lands where its speech started. */
export function setLiveTarget(next: Target | null) {
  target = next
}

/** The session page in front, for Read aloud: whose summaries are said. */
export const liveTarget = () => target

// Read aloud speaking: the microphone's VAD paused (what it held let go, nothing handed over later), and
// started again once the tail has passed (with nothing of before kept: the pipeline drops what overlapped).
let resumeAfterSpeech: ReturnType<typeof setTimeout> | undefined
useSpeech.subscribe((now, was) => {
  if (now.speaking === was.speaking) return
  clearTimeout(resumeAfterSpeech)
  if (now.speaking) {
    void vad?.pause()
    return
  }
  resumeAfterSpeech = setTimeout(() => {
    if (!useSpeech.getState().speaking && vad && useLive.getState().phase !== 'off') void vad.start()
  }, TAIL_MS)
})

// A listened session's spoken summary: said when it is the one in front (`speech.ts`).
spokenListeners.add((daemonId, frame) =>
  heardSummary(
    {
      key: entryKey(daemonId, frame.session_id),
      text: frame.text ?? null,
      reply: frame.reply ?? null,
      error: frame.error,
      language: frame.language,
    },
    target ? entryKey(target.daemonId, target.sessionId) : null,
  ),
)

export function setLiveOps(next: BoxOps) {
  ops = next
}

const pipeline = new LivePipeline({
  transcribe: (where, audio, ask) => transcribe(where, audio, ask),
  ops: () => ops ?? NO_OPS,
  cue: (cue) => playCue(cue),
  spot: (pcm) => (spotter ? spotter.spot(pcm) : Promise.resolve(undefined)), // undefined: not loaded
  heard,
  hearing: () => useLive.getState().speaking,
  speaking: () => useSpeech.getState().speaking || quiet(),
  overlapsSpeech,
  speech: (command) => (command === 'stop' ? (stopSpeaking(), true) : command === 'repeat' ? (void play(target), true) : readAll()),
  changed: () =>
    useLive.setState((s) => ({
      pending: pipeline.pending,
      then: pipeline.then,
      error: pipeline.error,
      phase: s.phase === 'off' || s.phase === 'starting' ? s.phase : pipeline.state,
    })),
  count,
})

const NO_OPS: BoxOps = { append: () => {}, clear: () => {}, undo: () => false, send: () => 'empty' }

async function transcribe(where: Target, audio: Blob, ask: Ask): Promise<{ text: string; language: string | null }> {
  const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === where.daemonId)
  if (!daemon) throw new Error('that daemon is gone')
  const result = await createDaemonClient(daemon).POST('/v1/asr', {
    params: {
      query: {
        source: 'live',
        hint: ask.hint ?? null,
        language: ask.language ?? null,
        // A possible command: the words of the languages listened for are its prompt.
        words: ask.hint === 'command' ? enabledPacks().flatMap((p) => Object.values(p.say)) : null,
      },
    },
    body: audio as never,
    bodySerializer: (body: unknown) => body as Blob,
    headers: { 'Content-Type': 'audio/wav' },
  })
  const said = unwrap(result)
  return { text: said.text.trim(), language: said.language ?? null }
}

/** Turns Live on (asking for the microphone) or off (letting it go). */
export async function toggleLive() {
  if (useLive.getState().phase !== 'off') return stopLive()
  unlockCues()
  useLive.setState({ phase: 'starting', error: null })
  void loadCommands()
  const run = ++runs // turned off (and maybe on again) before it started: this start is dropped
  try {
    const { MicVAD } = await import('@ricky0123/vad-web')
    let started: Target | null = null
    let heardFrom = 0 // when the segment being heard began (its lead-in included)
    const utterance = new Utterance()
    const made = await MicVAD.new({
      model: 'v5',
      baseAssetPath: VAD_ASSETS,
      onnxWASMBasePath: ORT_ASSETS,
      // A model this small needs no threads: none of their workers and shared memory stay with the page.
      ortConfig: (ort: { env: { logLevel?: string; wasm: { numThreads?: number } } }) => {
        ort.env.logLevel = 'error'
        ort.env.wasm.numThreads = 1
      },
      // The microphone chosen, with voice processing on or off (`mic.ts`). While Read aloud speaks the VAD
      // stops listening: with Live's call path open the microphone stays open meanwhile (the phone stays in
      // hands-free mode); without, it is let go and opened again after, as before.
      getStream: openMic,
      ...vadStreamOptions(() => callAudio() !== null),
      redemptionMs: PAUSE_MS,
      minSpeechMs: MIN_SPEECH_MS,
      preSpeechPadMs: LEAD_MS,
      positiveSpeechThreshold: 0.5,
      negativeSpeechThreshold: 0.35,
      onFrameProcessed: (p: { isSpeech: number }, frame: Float32Array) => {
        // Its loudness for the chip's wave, speech or not (a wrong or muted microphone stays flat); none while
        // Read aloud speaks (its own voice is not the owner's).
        publishLevel(quiet() ? 0 : rms(frame))
        const pcm = utterance.frame(p.isSpeech, frame)
        if (!pcm || !spotter || quiet()) return // Read aloud speaking: no command is heard either
        // Short, then a pause: a command said on its own is done now, not after the segment's end.
        const where = started
        void spotter.spot(pcm).then((command) => {
          if (!command || !utterance.claim(pcm)) return // not a command, or the speaker went on meanwhile
          void pipeline.spotted(command, where)
        })
      },
      onSpeechStart: () => {
        heardFrom = Date.now() - LEAD_MS
        utterance.start()
        started = target // where this segment belongs, wherever the owner goes before it ends
        useLive.setState({ speaking: true })
      },
      onVADMisfire: () => {
        utterance.end()
        useLive.setState({ speaking: false, quietSince: Date.now() })
        heard({ kind: 'ignored', why: 'too short' })
        pipeline.heardEnd() // a ⌘↵ waiting for it: nothing more to write, it sends now
      },
      onSpeechEnd: (audio: Float32Array) => {
        useLive.setState({ speaking: false, quietSince: Date.now() })
        try {
          heardSpeech(audio)
        } finally {
          pipeline.heardEnd() // a ⌘↵ waiting for this speech: sent once what it said has landed
        }
      },
    })
    function heardSpeech(audio: Float32Array) {
      // The segment holds the lead-in and the second of silence that ended it: its speech is what is between
      // (how long it was said decides whether it may be a command), and most of that silence is not sent.
      // A command already taken from its start (`claim`): only what was said after it is left, if anything.
      const taken = utterance.end()
      if (taken === null) return
      const heardTo = Date.now()
      if (overlapsSpeech(heardFrom, heardTo)) {
        // Begun or ended while Read aloud spoke, or in its tail: its own voice. Dropped, never uploaded.
        heard({ kind: 'ignored', why: 'speaking' })
        return count('dropped')
      }
      const whole = audio.subarray(0, Math.max(0, audio.length - ((PAUSE_MS - TAIL_KEPT_MS) * RATE) / 1000))
      const said = taken ? whole.subarray(Math.min(whole.length, (LEAD_MS * RATE) / 1000 + taken)) : whole
      if (taken && said.length < (MIN_SPEECH_MS * RATE) / 1000) return
      if (rms(said) < MIN_LEVEL) {
        heard({ kind: 'ignored', why: 'too quiet' })
        return count('dropped')
      }
      const speechMs = (n: number) => Math.max(0, (n / RATE) * 1000 - LEAD_MS - TAIL_KEPT_MS)
      if (seen(said)) return // the same speech handed over again: it is written once
      for (const part of parts(said)) {
        const ms = speechMs(part.length)
        void pipeline.segment({ target: started, audio: wav(part), ms, pcm: ms <= SHORT_MS ? part : undefined, heardFrom, heardTo })
      }
    }
    if (run !== runs) {
      await made.destroy().catch(() => undefined) // never two listening at once, each writing what it hears
      return
    }
    vad = made
    await vad.start()
    pipeline.state = 'listening'
    useLive.setState({ phase: 'listening' })
    logMedia('live', { ev: 'start' })
    watchDevices(true)
    await liveChanged(true) // Live's call path, when the setting says so (`call-audio.ts`)
    await holdScreen()
  } catch (error) {
    await stopLive()
    useLive.setState({ phase: 'error', error: micError(error) })
  }
}

export async function stopLive() {
  runs += 1
  pipeline.disarm() // a ⌘↵ waiting for speech goes with Live
  stopSpeaking() // Read aloud goes with Live
  const was = vad
  vad = null
  await was?.destroy().catch(() => undefined) // the microphone is let go
  spotter?.dispose() // the keyword spotter's Worker, its WebAssembly and model: nothing stays loaded
  spotter = null
  loading += 1 // a load still under way is dropped when it lands
  useLive.setState({ commands: { state: 'off' } })
  await wakeLock?.release().catch(() => undefined)
  wakeLock = null
  micClosed()
  watchDevices(false)
  await liveChanged(false)
  logMedia('live', { ev: 'stop' })
  publishLevel(0)
  useLive.setState({ phase: 'off', speaking: false })
}

// Read aloud's hub voice goes through Live's call path while it is open (`call-audio.ts`).
setCallPlayer(callAudio)

/** The audio devices as the browser lists them, logged when they change while Live is on (a car's
 *  Bluetooth coming or going): how many of each, and whether one is Bluetooth; never their names. */
async function logDevices(ev: string) {
  try {
    const devices = await navigator.mediaDevices.enumerateDevices()
    const bluetooth = (kind: MediaDeviceKind) =>
      devices.some((d) => d.kind === kind && /bluetooth|hands-?free|\bsco\b|\bhfp\b/i.test(d.label))
    logMedia('devices', {
      ev,
      inputs: devices.filter((d) => d.kind === 'audioinput').length,
      outputs: devices.filter((d) => d.kind === 'audiooutput').length,
      bluetoothIn: bluetooth('audioinput'),
      bluetoothOut: bluetooth('audiooutput'),
    })
  } catch {
    // no device list here
  }
}
const onDeviceChange = () => void logDevices('change')
function watchDevices(on: boolean) {
  const media = typeof navigator !== 'undefined' ? navigator.mediaDevices : undefined
  if (!media?.addEventListener) return
  if (on) {
    media.addEventListener('devicechange', onDeviceChange)
    void logDevices('live-start')
  } else media.removeEventListener('devicechange', onDeviceChange)
}

// --- a command said on its own, caught at the speaker's pause -----------------------------------------------

export const EARLY_PAUSE_MS = 300 // the pause after which a short utterance is spotted (the segment ends at 1000)
export const EARLY_MAX_MS = 1200 // spoken for longer, it is no command said on its own
const SPEECH_AT = 0.35 // a frame this likely to be speech counts as speech (the VAD's own end threshold)

/**
 * The utterance being said, frame by frame, to catch a command said on its own without waiting for the
 * segment's end: once its speaker pauses `EARLY_PAUSE_MS` after at most `EARLY_MAX_MS` of speech, `frame`
 * hands its audio (with the lead-in before it) to the keyword spotter, once. If the spotter hears a command
 * and the speaker has not gone on meanwhile, `claim` takes that audio: the command is done, and of the
 * segment the VAD ends with later, only what was said after it is left (`end`).
 */
export class Utterance {
  private ring: Float32Array[] = [] // the last LEAD_MS of audio before speech, for the lead-in
  private frames: Float32Array[] = []
  private lead = 0 // samples of lead-in at the start of `frames`
  private speaking = false
  private elapsedMs = 0
  private quietMs = 0
  private offered: Float32Array | null = null // handed to the spotter, not claimed yet
  private offeredAt = 0 // samples since the speech began, when offered
  private claimed: number | null = null // samples since the speech began that a command took
  private after = false // speech after the claimed part

  start() {
    this.speaking = true
    this.frames = [...this.ring]
    this.lead = this.ring.reduce((n, f) => n + f.length, 0)
    this.elapsedMs = this.quietMs = 0
    this.offered = null
    this.claimed = null
    this.after = false
  }

  /** Each frame the VAD read: the audio to spot, when it is the moment; else null. */
  frame(isSpeech: number, frame: Float32Array): Float32Array | null {
    frame = frame.slice() // the VAD may reuse its buffer
    const ms = (frame.length / RATE) * 1000
    if (!this.speaking) {
      this.ring.push(frame)
      while (this.ring.length > 1 && (this.ring.length - 1) * ms >= LEAD_MS) this.ring.shift()
      return null
    }
    this.frames.push(frame)
    this.elapsedMs += ms
    if (isSpeech >= SPEECH_AT) {
      this.quietMs = 0
      this.offered = null // going on: what was offered is not a command said on its own
      if (this.claimed !== null) this.after = true
      return null
    }
    this.quietMs += ms
    const spoken = this.elapsedMs - this.quietMs
    if (this.claimed !== null || this.offered || this.quietMs < EARLY_PAUSE_MS || spoken > EARLY_MAX_MS) return null
    if (this.quietMs - ms >= EARLY_PAUSE_MS) return null // offered at this pause already
    const pcm = new Float32Array(this.frames.reduce((n, f) => n + f.length, 0))
    let at = 0
    for (const f of this.frames) {
      pcm.set(f, at)
      at += f.length
    }
    this.offered = pcm
    this.offeredAt = at - this.lead
    return pcm
  }

  /** The spotter heard a command in what was offered: true when it may act (nothing was said since). */
  claim(pcm: Float32Array): boolean {
    if (this.offered !== pcm) return false
    this.offered = null
    this.claimed = this.offeredAt
    return true
  }

  /** The segment ended: 0 when no command was taken from it (all of it is for the pipeline), null when one
   *  took all of it, else how many samples since the speech began it took. */
  end(): number | null {
    this.speaking = false
    this.offered = null
    if (this.claimed === null) return 0
    return this.after ? this.claimed : null
  }
}

let loading = 0
let runs = 0 // each start of Live, and each stop: a start that lands after a newer one is dropped

const recent: string[] = [] // the last segments handed over, by their audio
/** Whether this speech was handed over just before (the VAD giving one segment twice). */
export function seen(audio: Float32Array): boolean {
  let sum = 0
  for (let i = 0; i < audio.length; i += 97) sum += audio[i]! * (i + 1)
  const key = `${audio.length}:${sum.toFixed(6)}`
  if (recent.includes(key)) return true
  recent.push(key)
  if (recent.length > 8) recent.shift()
  return false
}

/** The on-device voice commands, for the languages chosen: from the browser's cache (downloaded the first
 *  time). Live works without them meanwhile, or if they fail: commands are then read off the transcript. */
async function loadCommands() {
  const run = ++loading
  useLive.setState({ commands: { state: 'loading' } })
  const started = performance.now()
  try {
    const ready = await startSpotter(chosenLanguages(), (received, total) => {
      if (run === loading) useLive.setState({ commands: { state: 'loading', received, total } })
    })
    if (run !== loading) return ready.dispose() // Live was turned off meanwhile
    spotter = ready
    const seconds = ((performance.now() - started) / 1000).toFixed(1)
    useLive.setState({ commands: { state: 'ready', note: `ready in ${seconds} s` } })
  } catch (error) {
    if (run !== loading) return
    useLive.setState({ commands: { state: 'off', note: error instanceof Error ? error.message : String(error) } })
  }
}

/** ⌘↵ (Ctrl+Enter elsewhere) while Live is on: sends the box of the session page in front, as the spoken
 *  "send" does (after what is still being written lands). False: Live is off, or no page is in front. */
/** Speech ended this recently counts as still going (its next words may follow a short pause). */
export const QUIET_MS = 400

/** Live is busy with what is said: hearing it, writing it (uploading, transcribing), or it just paused. */
export function liveBusy(now = Date.now()): boolean {
  const { phase, speaking, pending, quietSince } = useLive.getState()
  if (phase === 'off' || phase === 'error') return false
  return speaking || pending > 0 || now - quietSince < QUIET_MS
}

export function sendFromKey(): boolean {
  const { phase } = useLive.getState()
  if (phase === 'off' || phase === 'error' || !target) return false
  void pipeline.keyed('send', target)
  return true
}

// While Live and Read aloud are on, the phone's media controls stay with this page (a car's steering wheel).
wireCarMedia({ live: useLive, send: sendFromKey })

export function resumeLive() {
  pipeline.resume()
}

/** Esc while a ⌘↵ waits for the speech being heard: it is let go (nothing sent). False when none waits. */
export function cancelArmedSend(): boolean {
  return pipeline.disarm()
}

export function pauseLive() {
  pipeline.pause()
}

function micError(error: unknown): string {
  if (error instanceof DOMException && (error.name === 'NotAllowedError' || error.name === 'SecurityError'))
    return 'Microphone access is blocked for this site.'
  if (error instanceof DOMException && error.name === 'NotFoundError') return 'No microphone found.'
  return `Live could not start: ${error instanceof Error ? error.message : String(error)}`
}

// --- the screen stays on while Live is (a phone in a car mount) ------------------------------------------

async function holdScreen() {
  const nav = navigator as Navigator & { wakeLock?: { request: (type: 'screen') => Promise<{ release: () => Promise<void> }> } }
  if (!nav.wakeLock || !matchMedia(TOUCH_QUERY).matches) return
  try {
    wakeLock = await nav.wakeLock.request('screen')
  } catch {
    wakeLock = null // not allowed now (a battery saver): Live works, the screen may dim
  }
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    // A wake lock ends when the page is hidden: taken again when it is back in front.
    if (document.visibilityState === 'visible' && vad && !wakeLock) void holdScreen()
    else if (document.visibilityState === 'hidden') wakeLock = null
  })
}

// --- audio -------------------------------------------------------------------------------------------------

export function rms(audio: Float32Array): number {
  let sum = 0
  for (const s of audio) sum += s * s
  return Math.sqrt(sum / Math.max(1, audio.length))
}

function parts(audio: Float32Array): Float32Array[] {
  const size = MAX_SEGMENT_S * RATE
  const out: Float32Array[] = []
  for (let i = 0; i < audio.length; i += size) out.push(audio.subarray(i, i + size))
  return out
}

/** 16 kHz mono 16-bit PCM WAV, as the daemon's speech to text takes it. */
export function wav(audio: Float32Array, rate = RATE): Blob {
  const data = new DataView(new ArrayBuffer(44 + audio.length * 2))
  const text = (at: number, s: string) => [...s].forEach((c, i) => data.setUint8(at + i, c.charCodeAt(0)))
  text(0, 'RIFF')
  data.setUint32(4, 36 + audio.length * 2, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  data.setUint32(16, 16, true)
  data.setUint16(20, 1, true) // PCM
  data.setUint16(22, 1, true) // mono
  data.setUint32(24, rate, true)
  data.setUint32(28, rate * 2, true)
  data.setUint16(32, 2, true)
  data.setUint16(34, 16, true)
  text(36, 'data')
  data.setUint32(40, audio.length * 2, true)
  audio.forEach((s, i) => data.setInt16(44 + i * 2, Math.max(-1, Math.min(1, s)) * 0x7fff, true))
  return new Blob([data], { type: 'audio/wav' })
}

// --- cues: a short sound for each thing done by voice, to follow without looking ------------------------------

let cues: AudioContext | null = null

// While Live's call path is open the cues play through it; this context, made on Live's tap before the
// microphone opened, would hold an output Chrome made as media for as long as it runs (Chromium picks an
// output's usage once, when it is made: `call-audio.ts`), so it is suspended meanwhile.
useCallRoute.subscribe(({ open }) => {
  if (open) void cues?.suspend().catch(() => undefined)
  else if (useLive.getState().phase !== 'off') void cues?.resume().catch(() => undefined)
})

/** Made on the tap that turns Live on: a browser lets a page play sound only after a gesture. */
function unlockCues() {
  try {
    cues ??= new AudioContext()
    void cues.resume()
  } catch {
    cues = null
  }
}

const TONES: Record<Cue, [number, number][]> = {
  sent: [
    [660, 0.07],
    [990, 0.09],
  ],
  paused: [
    [520, 0.08],
    [330, 0.12],
  ],
  resumed: [
    [330, 0.08],
    [520, 0.12],
  ],
  cleared: [
    [440, 0.06],
    [440, 0.06],
  ],
  undone: [[600, 0.08]],
  empty: [[220, 0.18]],
  error: [
    [200, 0.1],
    [180, 0.14],
  ],
}

export function playCue(cue: Cue) {
  // Through Live's call path while it is open, like Read aloud; else the page's own context.
  const call = callAudio()
  const context = call?.context ?? cues
  if (!context) return
  const out = call?.input ?? context.destination
  let at = context.currentTime
  for (const [hz, s] of TONES[cue]) {
    const osc = context.createOscillator()
    const gain = context.createGain()
    osc.type = cue === 'empty' || cue === 'error' ? 'triangle' : 'sine'
    osc.frequency.value = hz
    gain.gain.setValueAtTime(0.0001, at)
    gain.gain.exponentialRampToValueAtTime(0.12, at + 0.01) // subtle
    gain.gain.exponentialRampToValueAtTime(0.0001, at + s)
    osc.connect(gain).connect(out)
    osc.start(at)
    osc.stop(at + s + 0.02)
    at += s + 0.04
  }
}

// --- usage: segments and uploads per day, on this browser ------------------------------------------------------

const COUNTS_KEY = 'muxtower.live.counts'
type Counted = 'segment' | 'uploaded' | 'dropped' | 'command' | 'spotted'
type Counts = Record<string, Partial<Record<Counted, number>>>

function count(what: Counted) {
  try {
    const all = JSON.parse(localStorage.getItem(COUNTS_KEY) ?? '{}') as Counts
    const day = new Date().toISOString().slice(0, 10)
    const today = { ...all[day], [what]: (all[day]?.[what] ?? 0) + 1 }
    const kept = Object.fromEntries(
      Object.entries({ ...all, [day]: today })
        .sort()
        .slice(-30),
    )
    localStorage.setItem(COUNTS_KEY, JSON.stringify(kept))
  } catch {
    // storage blocked: not counted
  }
}

/** The counts kept, by day (for a look at real use: the daemon's audit log counts the uploads too). */
export function liveCounts(): Counts {
  try {
    return JSON.parse(localStorage.getItem(COUNTS_KEY) ?? '{}') as Counts
  } catch {
    return {}
  }
}
