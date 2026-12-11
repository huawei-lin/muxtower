import { describe, expect, it } from 'vitest'
import {
  ATTACK_MS,
  CYCLE_MS,
  RELEASE_MS,
  SETTLE_MS,
  Spring,
  WaveMotion,
  follow,
  targetAmplitude,
  wavePath,
  WAVE_FRONT,
  type WaveInput,
} from './wave-motion'

const SHAPE = WAVE_FRONT
/** The y of every point a path goes through (its curves' end points and controls). */
const ys = (d: string) => [...d.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map((m) => Number(m[2]))
/** The y of the points on the curve itself (each segment's end), not its controls. */
const ends = (d: string) =>
  d
    .split(/[MC]/)
    .filter(Boolean)
    .map((seg) => Number(seg.trim().split(' ').at(-1)))
const db = (n: number) => 10 ** (n / 20)
/** The front wave's height from crest to trough (px) at an amplitude, the most over its phases. */
const height = (amp: number) =>
  Math.max(
    ...Array.from({ length: 16 }, (_, i) => wavePath(amp, (i * Math.PI) / 8, SHAPE)).map(
      (d) => Math.max(...ends(d)) - Math.min(...ends(d)),
    ),
  )

describe('level → amplitude', () => {
  it('is flat below a room’s hum, full at a loud voice, and in between by loudness', () => {
    expect(targetAmplitude(0)).toBe(0)
    expect(targetAmplitude(NaN)).toBe(0)
    expect(targetAmplitude(db(-70))).toBe(0)
    expect(targetAmplitude(db(-54))).toBe(0)
    expect(targetAmplitude(db(-18))).toBe(1)
    expect(targetAmplitude(0.9)).toBe(1)
    const steps = [-52, -46, -38, -30, -22].map((n) => targetAmplitude(db(n)))
    expect(steps).toEqual([...steps].sort((a, b) => a - b)) // louder is taller
  })

  // What the VAD's rms() gives with Live's default voice processing (auto gain): ordinary speech at a phone
  // about -26 to -22 dBFS, a noise-suppressed room about -60 to -50.
  it('ordinary speech fills most of the box (10-14 px crest to trough); a room’s hum moves it 2 px at most', () => {
    for (const n of [-26, -24, -22]) {
      const amp = targetAmplitude(db(n))
      expect(amp, `${n} dBFS`).toBeGreaterThanOrEqual(0.75)
      expect(amp, `${n} dBFS`).toBeLessThanOrEqual(0.9)
      expect(height(amp), `${n} dBFS`).toBeGreaterThanOrEqual(10)
      expect(height(amp), `${n} dBFS`).toBeLessThanOrEqual(14)
    }
    for (const n of [-60, -55, -50]) expect(height(targetAmplitude(db(n))), `${n} dBFS`).toBeLessThanOrEqual(2)
  })
})

describe('easing (a fake clock: dt given)', () => {
  it('rises with the attack and falls with the release, never past the target', () => {
    expect(follow(0, 1, ATTACK_MS)).toBeCloseTo(1 - Math.exp(-1)) // one time constant: 63 % of the way
    expect(follow(1, 0, RELEASE_MS)).toBeCloseTo(Math.exp(-1))
    expect(follow(1, 0, ATTACK_MS)).toBeGreaterThan(0.7) // falling is slower than rising
    let x = 0
    for (let t = 0; t < 1000; t += 16) {
      x = follow(x, 1, 16)
      expect(x).toBeLessThanOrEqual(1)
    }
    expect(x).toBeGreaterThan(0.999)
  })

  it('is the same at 30 or 120 frames a second', () => {
    let slow = 0
    let fast = 0
    for (let i = 0; i < 6; i++) slow = follow(slow, 1, 1000 / 30)
    for (let i = 0; i < 24; i++) fast = follow(fast, 1, 1000 / 120)
    expect(slow).toBeCloseTo(fast, 6)
  })

  it('a spring settles in about SETTLE_MS without overshoot, and keeps going smoothly when retargeted', () => {
    const s = new Spring(0)
    let t = 0
    while (s.x < 0.95) {
      s.step(1, 16)
      t += 16
      expect(s.x).toBeLessThanOrEqual(1)
    }
    expect(t).toBeGreaterThan(SETTLE_MS * 0.8)
    expect(t).toBeLessThan(SETTLE_MS * 1.2)
    // Mid-way back to 0, then to 1 again: no jump between frames, and it carries its speed.
    const r = new Spring(0)
    for (let i = 0; i < 6; i++) r.step(1, 16)
    let was = r.x
    for (let i = 0; i < 40; i++) {
      r.step(i < 5 ? 0 : 1, 16)
      expect(Math.abs(r.x - was)).toBeLessThan(0.12)
      expect(r.x).toBeGreaterThanOrEqual(0)
      expect(r.x).toBeLessThanOrEqual(1)
      was = r.x
    }
  })
})

describe('the wave', () => {
  const run = (m: WaveMotion, input: WaveInput, ms: number) => {
    let done = false
    for (let t = 0; t < ms; t += 16) done = m.step(16, input)
    return done
  }
  const loud: WaveInput = { level: db(-24), state: 'listening', covered: false, still: false }

  it('ripples with the level, flat when quiet, and then needs no more frames', () => {
    const m = new WaveMotion()
    run(m, loud, 300)
    expect(m.amp).toBeGreaterThan(0.7)
    expect(m.live.x).toBeGreaterThan(0.95) // the tint, eased in
    expect(run(m, { ...loud, level: 0 }, 2000)).toBe(true) // flat and still: the loop may stop
    expect(m.amp).toBe(0)
  })

  it('stays flat while idle (starting, paused, Read aloud speaking), whatever the level', () => {
    const m = new WaveMotion()
    expect(run(m, { ...loud, state: 'idle' }, 500)).toBe(true)
    expect(m.amp).toBe(0)
    expect(m.live.x).toBe(0) // the idle tone
    run(m, loud, 300)
    expect(m.amp).toBeGreaterThan(0.5)
    run(m, { ...loud, state: 'idle' }, 2000) // Read aloud starts speaking: it eases flat, still loud input
    expect(m.amp).toBe(0)
  })

  it('takes the accent while speech is heard, eased', () => {
    const m = new WaveMotion()
    run(m, loud, 500)
    m.step(16, { ...loud, state: 'hearing' })
    expect(m.hot.x).toBeGreaterThan(0)
    expect(m.hot.x).toBeLessThan(0.2) // not snapped
    run(m, { ...loud, state: 'hearing' }, 800)
    expect(m.hot.x).toBe(1)
  })

  it('travels about a cycle per CYCLE_MS; under reduced motion it does not travel, its height still follows', () => {
    const m = new WaveMotion()
    run(m, loud, 300)
    const before = m.phase
    m.step(16, loud)
    expect(m.phase - before).toBeCloseTo((2 * Math.PI * 16) / CYCLE_MS)
    const still = new WaveMotion()
    const input = { ...loud, still: true }
    run(still, input, 300)
    const phase = still.phase
    const amp = still.amp
    run(still, input, 300)
    expect(still.phase).toBe(phase)
    expect(amp).toBeGreaterThan(0.5)
    const quieter = still.amp
    run(still, { ...input, level: db(-40) }, 600)
    expect(still.amp).toBeLessThan(quieter)
  })
})

describe('the path', () => {
  it('reads as a wave: 2-3 wavelengths across', () => {
    const y = ends(wavePath(1, 0.3, SHAPE))
    let crests = 0
    for (let i = 1; i < y.length - 1; i++) if (y[i] < y[i - 1] && y[i] <= y[i + 1]) crests++
    expect(crests).toBeGreaterThanOrEqual(2)
    expect(crests).toBeLessThanOrEqual(3)
  })

  it('is a straight line at the middle when flat', () => {
    expect(new Set(ys(wavePath(0, 1, SHAPE)))).toEqual(new Set([8]))
  })

  it('is smooth curves, tapered to the middle at both ends, inside its box', () => {
    for (let phase = 0; phase < 7; phase += 0.5) {
      const d = wavePath(1, phase, SHAPE)
      expect(d).toMatch(/^M1\.5 8C/) // starts on the middle line, then curves (no straight segments)
      expect(d).not.toMatch(/L/)
      expect(d.endsWith(' 22.5 8')).toBe(true)
      for (const y of ys(d)) {
        expect(y).toBeGreaterThanOrEqual(0.5) // with its 2 px stroke, inside the 16 px box
        expect(y).toBeLessThanOrEqual(15.5)
      }
    }
  })
})
