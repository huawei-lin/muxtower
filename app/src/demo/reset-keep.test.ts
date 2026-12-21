import { expect, it } from 'vitest'

it('with ?keep, a visit keeps what the demo stored last time (an e2e reload that should remember)', async () => {
  history.replaceState(null, '', '/?keep&logos=none')
  globalThis.localStorage.setItem('muxtower-demo:muxtower.tip.vendor-logos', '1')
  await import('./reset')
  expect(localStorage.getItem('muxtower.tip.vendor-logos')).toBe('1')
  history.replaceState(null, '', '/')
})
