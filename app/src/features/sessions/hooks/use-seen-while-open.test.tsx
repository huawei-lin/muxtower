import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { useSeenWhileOpen } from './use-seen-while-open'

const sendRead = vi.fn()
vi.mock('../api/use-session-marks', () => ({ useSendRead: () => sendRead }))

const session = (overrides: Partial<Session> = {}): Session => ({ id: 's1', unread: false, archived_at: null, ...overrides }) as Session

describe('useSeenWhileOpen', () => {
  afterEach(() => {
    sendRead.mockReset()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('skips marking read while the window is unfocused, and marks read once focused', () => {
    vi.useFakeTimers()
    let focused = false
    vi.spyOn(document, 'hasFocus').mockImplementation(() => focused)
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })

    const { rerender } = renderHook(({ s }) => useSeenWhileOpen('d1', s), {
      initialProps: { s: session({ unread: false }) },
    })
    expect(sendRead).not.toHaveBeenCalled()

    vi.advanceTimersByTime(60_000)
    expect(sendRead).not.toHaveBeenCalled()

    rerender({ s: session({ unread: true }) })
    expect(sendRead).not.toHaveBeenCalled()

    focused = true
    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    expect(sendRead).toHaveBeenCalledWith({ daemonId: 'd1', sessionId: 's1', read: true })
  })
})
