import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  clearAllSessionScroll,
  getConversationOpened,
  getConversationScroll,
  getTerminalScroll,
  registerSessionTabCleanup,
  setConversationOpened,
  setConversationScroll,
  setTerminalScroll,
} from './session-scroll'
import { makeSessionTab } from '@/features/sessions/model/tabs'
import { useSessionTabs } from '@/features/sessions/tabs-store'

describe('session scroll memory', () => {
  beforeEach(() => {
    clearAllSessionScroll()
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [], activeKey: null })
  })

  it('stores and clears conversation scroll, opened disclosures, and terminal scroll independently', () => {
    setConversationScroll('d1/s1', { top: 420, anchorKey: 'msg-12', anchorOffset: -6, lastKey: 'msg-40' })
    setConversationOpened('d1/s1', new Set(['tools-4', 'prompt-7']))
    setTerminalScroll('d1/s1', { top: 180, fromBottom: 340 })

    expect(getConversationScroll('d1/s1')).toEqual({ top: 420, anchorKey: 'msg-12', anchorOffset: -6, lastKey: 'msg-40' })
    expect(getConversationOpened('d1/s1')).toEqual(new Set(['tools-4', 'prompt-7']))
    expect(getTerminalScroll('d1/s1')).toEqual({ top: 180, fromBottom: 340 })

    setConversationScroll('d1/s1', null)
    expect(getConversationScroll('d1/s1')).toBeUndefined()
    expect(getConversationOpened('d1/s1')).toEqual(new Set(['tools-4', 'prompt-7']))
    expect(getTerminalScroll('d1/s1')).toEqual({ top: 180, fromBottom: 340 })

    setConversationOpened('d1/s1', new Set())
    expect(getConversationOpened('d1/s1')).toBeUndefined()
  })

  it('preserves scroll and disclosures across tab switches, and clears when a tab is closed, replaced, or tabs are disabled', () => {
    const a = makeSessionTab('d1', 's1', 'One')
    const b = makeSessionTab('d1', 's2', 'Two')
    const c = makeSessionTab('d1', 's3', 'Three')

    useSessionTabs.getState().openTab(a, { mode: 'new' })
    useSessionTabs.getState().openTab(b, { mode: 'new' })
    setConversationScroll(a.key, { top: 600, anchorKey: 'row-20', anchorOffset: 5 })
    setConversationOpened(a.key, new Set(['tools-1']))
    setTerminalScroll(b.key, { top: 300, fromBottom: 500 })

    // Switching back to tab A keeps both open tabs' scroll states intact
    useSessionTabs.getState().openTab(a, { mode: 'replace' })
    expect(getConversationScroll(a.key)?.top).toBe(600)
    expect(getConversationOpened(a.key)).toEqual(new Set(['tools-1']))
    expect(getTerminalScroll(b.key)).toEqual({ top: 300, fromBottom: 500 })

    // Replacing unpinned tab A with C clears A's saved scroll and opened set, keeps B's
    useSessionTabs.getState().openTab(c, { mode: 'replace' })
    expect(getConversationScroll(a.key)).toBeUndefined()
    expect(getConversationOpened(a.key)).toBeUndefined()
    expect(getTerminalScroll(b.key)).toEqual({ top: 300, fromBottom: 500 })

    // Closing tab B clears B's saved scroll
    useSessionTabs.getState().closeTab(b.key)
    expect(getTerminalScroll(b.key)).toBeUndefined()

    // Disabling tabs clears all saved scroll state
    setConversationScroll(c.key, { top: 200 })
    setConversationOpened(c.key, new Set(['tools-2']))
    useSessionTabs.getState().setEnabled(false)
    expect(getConversationScroll(c.key)).toBeUndefined()
    expect(getConversationOpened(c.key)).toBeUndefined()
  })

  it('notifies registered session tab cleanup listeners on close, replace, and disable', () => {
    const cleanup = vi.fn()
    const unregister = registerSessionTabCleanup(cleanup)
    try {
      const a = makeSessionTab('d1', 's1', 'One')
      const b = makeSessionTab('d1', 's2', 'Two')
      const c = makeSessionTab('d1', 's3', 'Three')

      useSessionTabs.getState().openTab(a, { mode: 'new' })
      useSessionTabs.getState().openTab(b, { mode: 'new' })
      useSessionTabs.getState().openTab(a, { mode: 'replace' })
      expect(cleanup).not.toHaveBeenCalled()

      useSessionTabs.getState().openTab(c, { mode: 'replace' })
      expect(cleanup).toHaveBeenCalledWith(a.key)

      useSessionTabs.getState().closeTab(b.key)
      expect(cleanup).toHaveBeenCalledWith(b.key)

      useSessionTabs.getState().setEnabled(false)
      expect(cleanup).toHaveBeenCalledWith(null)
    } finally {
      unregister()
    }
  })
})
