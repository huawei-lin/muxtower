import { Profiler } from 'react'
import { act, render } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { LevelSource, WaveState } from '@/lib/wave-motion'
import { LevelWave } from './level-wave'

// A fake frame clock: requestAnimationFrame callbacks run only when `frames` says so, 16 ms apart.
let pending: FrameRequestCallback[] = []
let now = 0
const frames = (n: number) => {
  for (let i = 0; i < n; i++) {
    now += 16
    const run = pending
    pending = []
    run.forEach((cb) => cb(now))
  }
}
let reduced = false
beforeEach(() => {
  pending = []
  now = 1000
  reduced = false
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => (pending.push(cb), pending.length))
  vi.stubGlobal('cancelAnimationFrame', () => void (pending = []))
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: reduced && q.includes('reduced-motion'),
    addEventListener() {},
    removeEventListener() {},
  }))
})
afterEach(() => vi.unstubAllGlobals())

/** A level source the test drives. */
function source() {
  let level = 0
  const listeners = new Set<() => void>()
  const src: LevelSource = { read: () => level, subscribe: (l) => (listeners.add(l), () => void listeners.delete(l)) }
  return {
    src,
    set(v: number) {
      level = v
      listeners.forEach((l) => l())
    },
  }
}
const path = () => document.querySelector('.level-wave-front')!.getAttribute('d')!
const flat = () => /^M1\.5 8(C[\d.]+ 8 [\d.]+ 8 [\d.]+ 8)+$/.test(path())

function mount(state: WaveState, mic = source()) {
  let renders = 0
  const view = (s: WaveState, covered = false) => (
    <Profiler id="wave" onRender={() => void (renders += 1)}>
      <LevelWave source={mic.src} state={s} covered={covered} cover={<span>ear</span>} />
    </Profiler>
  )
  const r = render(view(state))
  return { mic, renders: () => renders, rerender: (s: WaveState, covered?: boolean) => r.rerender(view(s, covered)), unmount: r.unmount }
}

it('follows the level frame by frame without rendering React, and goes flat (and still) when it is quiet', () => {
  const { mic, renders } = mount('listening')
  frames(40) // the colour settles in; then nothing to do
  expect(pending).toHaveLength(0)
  expect(flat()).toBe(true)
  act(() => mic.set(0.0015)) // a room's hum (-56 dBFS): below what moves it, so not even a frame is asked for
  expect(pending).toHaveLength(0)
  const before = renders()
  const seen = new Set<string>()
  for (let i = 0; i < 60; i++) {
    act(() => mic.set(0.02 + 0.05 * Math.abs(Math.sin(i / 5)))) // a VAD frame every ~32 ms
    frames(2)
    seen.add(path())
  }
  expect(renders()).toBe(before) // 60 levels, 120 frames: not one render
  expect(seen.size).toBeGreaterThan(100 / 2) // drawn anew each frame
  expect(flat()).toBe(false)
  act(() => mic.set(0))
  frames(150)
  expect(flat()).toBe(true)
  expect(pending).toHaveLength(0) // flat costs nothing: no frame asked for
})

it('stays flat while idle (starting, paused, Read aloud speaking), however loud the input', () => {
  const { mic, rerender } = mount('idle')
  act(() => mic.set(0.3))
  frames(30)
  expect(flat()).toBe(true)
  expect(pending).toHaveLength(0) // a level while idle does not even wake it
  rerender('listening')
  frames(10)
  expect(flat()).toBe(false)
  rerender('idle')
  frames(150)
  expect(flat()).toBe(true)
  expect(document.querySelector('[data-wave-state]')!.getAttribute('data-wave-state')).toBe('idle')
})

it('eases its colour and its cover in from where they are', () => {
  const { rerender } = mount('listening')
  const box = document.querySelector<HTMLElement>('.level-wave')!
  const live = () => Number(box.style.getPropertyValue('--wave-live'))
  frames(2)
  expect(live()).toBeGreaterThan(0)
  expect(live()).toBeLessThan(0.3)
  frames(40)
  expect(live()).toBe(1)
  rerender('idle', true) // paused: the icon over the flattened wave
  frames(3)
  const cover = Number(box.style.getPropertyValue('--wave-cover'))
  expect(cover).toBeGreaterThan(0)
  expect(cover).toBeLessThan(0.5)
  rerender('listening', false) // resumed mid-way: back from where it is, no jump
  frames(1)
  expect(Math.abs(Number(box.style.getPropertyValue('--wave-cover')) - cover)).toBeLessThan(0.15)
})

it('under reduced motion it does not travel; its height still follows the level', () => {
  reduced = true
  const { mic } = mount('listening')
  act(() => mic.set(0.05))
  frames(60) // risen to the level
  const a = path()
  frames(5)
  expect(path()).toBe(a) // the same level: the same still shape
  act(() => mic.set(0.01))
  frames(60)
  expect(path()).not.toBe(a) // quieter: lower
  expect(flat()).toBe(false)
})

it('stops when the page is hidden or it unmounts', () => {
  const { mic, unmount } = mount('listening')
  act(() => mic.set(0.05))
  frames(2)
  expect(pending.length).toBe(1)
  Object.defineProperty(document, 'hidden', { configurable: true, value: true })
  document.dispatchEvent(new Event('visibilitychange'))
  expect(pending).toHaveLength(0)
  act(() => mic.set(0.06))
  expect(pending).toHaveLength(0)
  Object.defineProperty(document, 'hidden', { configurable: true, value: false })
  document.dispatchEvent(new Event('visibilitychange'))
  expect(pending.length).toBe(1)
  unmount()
  expect(pending).toHaveLength(0)
})
