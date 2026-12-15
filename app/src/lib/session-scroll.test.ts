import { beforeEach, describe, expect, it } from 'vitest'
import { clearAllSessionScroll, getConversationScroll, getTerminalScroll, setConversationScroll, setTerminalScroll } from './session-scroll'
import { makeSessionTab } from '@/features/sessions/model/tabs'
import { useSessionTabs } from '@/features/sessions/tabs-store'

describe('session scroll memory', () => {
  beforeEach(() => {
    clearAllSessionScroll()
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [], activeKey: null })
  })

  it('stores and clears conversation and terminal scroll positions independently', () => {
    setConversationScroll('d1/s1', { top: 420, anchorKey: 'msg-12', anchorOffset: 18, lastKey: 'msg-40' })
    setTerminalScroll('d1/s1', { top: 180 })

    expect(getConversationScroll('d1/s1')).toEqual({ top: 420, anchorKey: 'msg-12', anchorOffset: 18, lastKey: 'msg-40' })
    expect(getTerminalScroll('d1/s1')).toEqual({ top: 180 })

    setConversationScroll('d1/s1', null)
    expect(getConversationScroll('d1/s1')).toBeUndefined()
    expect(getTerminalScroll('d1/s1')).toEqual({ top: 180 })
  })

  it('preserves scroll across tab switches, and clears when a tab is closed, replaced, or tabs are disabled', () => {
    const a = makeSessionTab('d1', 's1', 'One')
    const b = makeSessionTab('d1', 's2', 'Two')
    const c = makeSessionTab('d1', 's3', 'Three')

    useSessionTabs.getState().openTab(a, { mode: 'new' })
    useSessionTabs.getState().openTab(b, { mode: 'new' })
    setConversationScroll(a.key, { top: 600, anchorKey: 'row-20', anchorOffset: 5 })
    setTerminalScroll(b.key, { top: 300 })

    // Switching back to tab A keeps both open tabs' scroll states intact
    useSessionTabs.getState().openTab(a, { mode: 'replace' })
    expect(getConversationScroll(a.key)?.top).toBe(600)
    expect(getTerminalScroll(b.key)?.top).toBe(300)

    // Replacing unpinned tab A with C clears A's saved scroll, keeps B's
    useSessionTabs.getState().openTab(c, { mode: 'replace' })
    expect(getConversationScroll(a.key)).toBeUndefined()
    expect(getTerminalScroll(b.key)?.top).toBe(300)

    // Closing tab B clears B's saved scroll
    useSessionTabs.getState().closeTab(b.key)
    expect(getTerminalScroll(b.key)).toBeUndefined()

    // Disabling tabs clears all saved scroll state
    setConversationScroll(c.key, { top: 200 })
    useSessionTabs.getState().setEnabled(false)
    expect(getConversationScroll(c.key)).toBeUndefined()
  })
})
