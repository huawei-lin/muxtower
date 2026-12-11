/**
 * The motion of a level wave (`components/ui/level-wave.tsx`): pure, frame by frame, so it is tested with a
 * fake clock. A microphone's loudness (RMS) becomes a target height; the height follows it with an attack and
 * a release; the colour and what shows (the wave or a cover in its place) move like a critically damped
 * spring, so a change of state mid-way carries on from where it is, never from the start, and never past.
 */

/** A live loudness, read when a frame is drawn: 0 when nothing came lately. `subscribe` is told of each new
 *  value (so a still wave wakes up), never asked to render anything. */
export interface LevelSource {
  read(now: number): number
  subscribe(listener: () => void): () => void
}

/** What the wave says: `idle` (nothing listened to: flat, in the idle tone), `listening` (the microphone open:
 *  its level, in a tint of the accent) or `hearing` (speech heard: its level, in the accent). */
export type WaveState = 'idle' | 'listening' | 'hearing'

export const ATTACK_MS = 60 // the height rising to a louder level: time constant
export const RELEASE_MS = 250 // falling back to a quieter one
export const SETTLE_MS = 280 // a spring's change (colour, wave ↔ cover): 95 % of the way by then
export const CYCLE_MS = 700 // one wavelength travels past in this long
export const MAX_STEP_MS = 64 // a longer gap between frames (a busy page) is taken as this, not jumped across

// The level, in dBFS, from flat to full height, as the VAD's frames (32 ms) measure it with Live's default voice
// processing (auto gain on): a noise-suppressed room about -60 to -50, ordinary speech at a phone about -26 to
// -22 (syllables louder, the gaps between them quieter). Linear in dB between (loudness as it is heard), the
// floor low enough that a room's hum is a barely moving line (under 2 px) and ordinary speech lands at 75-90 %
// of full height (10-14 px from crest to trough).
const FLOOR_DB = -54
const FULL_DB = -18

/** The height a level asks for (0 flat … 1 full), by its loudness. */
export function targetAmplitude(level: number): number {
  if (!(level > 0)) return 0
  const db = 20 * Math.log10(level)
  return Math.min(1, Math.max(0, (db - FLOOR_DB) / (FULL_DB - FLOOR_DB)))
}

/** One frame of following a target: up with the attack, down with the release (exponential, so it eases out
 *  and never overshoots, whatever the frame rate). */
export function follow(current: number, target: number, dtMs: number): number {
  const tau = target > current ? ATTACK_MS : RELEASE_MS
  return target + (current - target) * Math.exp(-dtMs / tau)
}

const OMEGA = 4.74 / (SETTLE_MS / 1000) // a critically damped spring 95 % settled at SETTLE_MS

/** A critically damped spring: eases in and out, keeps its speed when its target moves, never overshoots. */
export class Spring {
  v = 0
  x: number
  constructor(x = 0) {
    this.x = x
  }
  step(target: number, dtMs: number) {
    const t = dtMs / 1000
    const d = this.x - target
    const e = Math.exp(-OMEGA * t)
    const k = this.v + OMEGA * d
    this.x = target + (d + k * t) * e
    this.v = (this.v - OMEGA * k * t) * e
    if (Math.abs(this.x - target) < 1e-3 && Math.abs(this.v) < 1e-2) {
      this.x = target
      this.v = 0
    }
  }
  settled(target: number) {
    return this.x === target && this.v === 0
  }
}

export interface WaveInput {
  level: number
  state: WaveState
  /** Something shows in the wave's place (a paused chip's icon): the wave fades out under it. */
  covered: boolean
  /** Reduced motion: no sideways travel (the height still follows the level). */
  still: boolean
}

/** The wave's state, a frame at a time: its height (0…1), phase (radians), and the springs `live` (idle tone
 *  → tint), `hot` (tint → accent) and `cover` (wave → cover). */
export class WaveMotion {
  amp = 0
  phase = Math.PI / 2
  readonly live = new Spring(0)
  readonly hot = new Spring(0)
  readonly cover = new Spring(0)

  /** Moves on by `dtMs`; true once nothing moves any more (flat, every spring at rest): no frame is needed. */
  step(dtMs: number, input: WaveInput): boolean {
    const dt = Math.min(Math.max(dtMs, 0), MAX_STEP_MS)
    const target = input.state === 'idle' ? 0 : targetAmplitude(input.level)
    this.amp = follow(this.amp, target, dt)
    if (this.amp < 1e-3 && target === 0) this.amp = 0
    if (input.still) this.phase = Math.PI / 2
    else if (this.amp > 0) this.phase = (this.phase + (2 * Math.PI * dt) / CYCLE_MS) % (2 * Math.PI)
    const live = input.state === 'idle' ? 0 : 1
    const hot = input.state === 'hearing' ? 1 : 0
    const cover = input.covered ? 1 : 0
    this.live.step(live, dt)
    this.hot.step(hot, dt)
    this.cover.step(cover, dt)
    return this.amp === 0 && this.live.settled(live) && this.hot.settled(hot) && this.cover.settled(cover)
  }
}

export interface PathShape {
  width: number
  height: number
  /** Wavelengths across the width. */
  cycles: number
  /** Kept clear at each end (the round cap's half width and a little). */
  inset: number
  /** Half the height the wave may take at full amplitude. */
  reach: number
}

export const WAVE_BOX = { width: 24, height: 16 }
/** The wave in front: 2.5 wavelengths across, up to 14 px from crest to trough (with its 2 px line, the box). */
export const WAVE_FRONT: PathShape = { ...WAVE_BOX, cycles: 2.5, inset: 1.5, reach: 7 }
/** The fainter wave behind, for depth: fewer wavelengths, this much of the height, this far behind (radians). */
export const WAVE_BACK: PathShape = { ...WAVE_BOX, cycles: 2, inset: 2, reach: 7 }
export const BACK_SHARE = 0.75
export const BACK_LAG = 2.1
const SAMPLES = 28 // points along it (about 11 a wavelength), joined by curves (Catmull-Rom as cubic Béziers)

/** The wave as an SVG path: a sine under an envelope that tapers it to the middle line at both ends, its
 *  points joined by cubic curves. `amp` 0 is a straight line. */
export function wavePath(amp: number, phase: number, shape: PathShape): string {
  const { width, height, cycles, inset, reach } = shape
  const mid = height / 2
  const span = width - 2 * inset
  const pts: [number, number][] = []
  for (let i = 0; i <= SAMPLES; i++) {
    const t = i / SAMPLES
    const envelope = Math.sin(Math.PI * t) ** 0.5 // broad in the middle, to 0 at the ends
    pts.push([inset + span * t, mid - amp * reach * envelope * Math.sin(2 * Math.PI * cycles * t - phase)])
  }
  const f = (n: number) => (Math.round(n * 100) / 100).toString()
  let d = `M${f(pts[0][0])} ${f(pts[0][1])}`
  for (let i = 0; i < SAMPLES; i++) {
    const p0 = pts[Math.max(0, i - 1)]
    const p1 = pts[i]
    const p2 = pts[i + 1]
    const p3 = pts[Math.min(SAMPLES, i + 2)]
    d += `C${f(p1[0] + (p2[0] - p0[0]) / 6)} ${f(p1[1] + (p2[1] - p0[1]) / 6)} ${f(p2[0] - (p3[0] - p1[0]) / 6)} ${f(p2[1] - (p3[1] - p1[1]) / 6)} ${f(p2[0])} ${f(p2[1])}`
  }
  return d
}
