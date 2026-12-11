import { expect, it, vi } from 'vitest'
import { STALE_MS, micLevel, publishLevel } from './level'

it("hands each frame's level to who listens, and reads 0 once the frames stop", () => {
  const heard = vi.fn()
  const stop = micLevel.subscribe(heard)
  publishLevel(0.1, 1000)
  expect(heard).toHaveBeenCalledTimes(1)
  expect(micLevel.read(1010)).toBe(0.1)
  expect(micLevel.read(1000 + STALE_MS + 1)).toBe(0) // the VAD paused (Read aloud) or stopped: flat
  stop()
  publishLevel(0.2, 2000)
  expect(heard).toHaveBeenCalledTimes(1)
})
