import { act } from '@testing-library/react'
import { vi } from 'vitest'

/** `document.fonts` as a page loading a web font has it: `status`, `ready`, and its `loadingdone` event. */
export function fontsLoading(status: 'loading' | 'loaded') {
  const fonts = Object.assign(new EventTarget(), { status, ready: Promise.resolve() })
  const own = Object.getOwnPropertyDescriptor(document, 'fonts')
  Object.defineProperty(document, 'fonts', { configurable: true, value: fonts })
  vi.stubGlobal('requestAnimationFrame', (then: FrameRequestCallback) => (then(0), 1))
  const loaded = () => act(() => void fonts.dispatchEvent(new Event('loadingdone')))
  const restore = () => {
    if (own) Object.defineProperty(document, 'fonts', own)
    else Reflect.deleteProperty(document, 'fonts')
  }
  return { loaded, restore }
}
