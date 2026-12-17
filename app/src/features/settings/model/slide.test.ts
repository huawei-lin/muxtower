import { expect, it } from 'vitest'
import { SETTINGS_SLIDE, depthOf } from './slide'

const types = (from: string | undefined, to: string) =>
  SETTINGS_SLIDE.types({ fromLocation: from === undefined ? undefined : { pathname: from }, toLocation: { pathname: to } })

it('depth: the home 0, a category 1, a sub-page or a machine 2; elsewhere none', () => {
  expect(depthOf('/settings')).toBe(0)
  expect(depthOf('/settings/voice')).toBe(1)
  expect(depthOf('/settings/voice/dictionary')).toBe(2)
  expect(depthOf('/settings/machines/h1/laptop')).toBe(2)
  expect(depthOf('/app/settings/voice')).toBe(1) // under a base path
  expect(depthOf('/inbox')).toBeNull()
})

it('deeper slides in, shallower out, a sibling swaps; from or to the rest of the app, nothing', () => {
  expect(types('/settings', '/settings/voice')).toEqual(['slide-push'])
  expect(types('/settings/voice/dictionary', '/settings/voice')).toEqual(['slide-pop'])
  expect(types('/settings/voice', '/settings/teams')).toBe(false)
  expect(types('/inbox', '/settings/voice')).toBe(false)
  expect(types(undefined, '/settings')).toBe(false)
})
