import { afterEach, expect, it, vi } from 'vitest'
import { fontsLoading } from '@/test/fonts'
import { onFontsLoaded } from './fonts'

afterEach(() => vi.unstubAllGlobals())

it('calls back on each font loaded, and once they are ready if some are loading; never after it is stopped', async () => {
  const fonts = fontsLoading('loading')
  try {
    const then = vi.fn()
    const stop = onFontsLoaded(then)
    await Promise.resolve() // `ready`
    expect(then).toHaveBeenCalledTimes(1)
    fonts.loaded()
    expect(then).toHaveBeenCalledTimes(2)
    stop()
    fonts.loaded()
    expect(then).toHaveBeenCalledTimes(2)
  } finally {
    fonts.restore()
  }
})

it('all loaded already: only a later font calls back', async () => {
  const fonts = fontsLoading('loaded')
  try {
    const then = vi.fn()
    const stop = onFontsLoaded(then)
    await Promise.resolve()
    expect(then).not.toHaveBeenCalled()
    fonts.loaded()
    expect(then).toHaveBeenCalledTimes(1)
    stop()
  } finally {
    fonts.restore()
  }
})
