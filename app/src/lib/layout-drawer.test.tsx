import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { openLayers, resetBackStack } from '@/components/ui/back-stack'
import { drawerDepth, useDrawerHistory, useLayoutDrawer } from './layout-drawer'

// The phone's two levels: the list's drawer, and the sidebar over it. Each has its own history entry, so Back
// closes one level at a time; closed another way, both entries are taken back at once.
const state = () => useLayoutDrawer.getState()

beforeEach(() => {
  resetBackStack()
  history.replaceState(null, '', location.href)
  useLayoutDrawer.setState({ open: false, sidebarOpen: false })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
})

describe('the level stack', () => {
  it('counts the levels open; closing the list’s drawer closes the sidebar over it', () => {
    expect(drawerDepth(state())).toBe(0)
    act(() => state().setOpen(true))
    expect(drawerDepth(state())).toBe(1)
    act(() => state().setSidebarOpen(true))
    expect(drawerDepth(state())).toBe(2)
    act(() => state().setOpen(false))
    expect(state().sidebarOpen).toBe(false)
    expect(drawerDepth(state())).toBe(0)
  })

  it('a sidebar asked open with the list’s drawer shut is no level', () => {
    act(() => state().setSidebarOpen(true))
    expect(drawerDepth(state())).toBe(0)
  })
})

describe('Back, a level at a time', () => {
  // The levels are layers of the back stack (`components/ui/back-stack.ts`, tested there for the history
  // itself); here, that each level is one and Back closes the right one.
  const pressBack = async () => {
    const popped = new Promise<void>((done) => window.addEventListener('popstate', () => setTimeout(done, 0), { once: true }))
    history.back()
    await act(() => popped)
  }

  it('pushes an entry per level; Back closes the sidebar, then the list’s drawer', async () => {
    const pushed = vi.spyOn(history, 'pushState')
    renderHook(() => useDrawerHistory(true))
    act(() => state().setOpen(true))
    act(() => state().setSidebarOpen(true))
    expect(pushed).toHaveBeenCalledTimes(2)
    expect(openLayers()).toBe(2)
    await pressBack()
    expect(state()).toMatchObject({ open: true, sidebarOpen: false })
    await pressBack()
    expect(state().open).toBe(false)
    expect(pushed).toHaveBeenCalledTimes(2) // nothing pushed again on the way down
  })

  it('both closed another way (a layout picked, Esc twice in a frame): both entries taken back in one go', () => {
    vi.useFakeTimers()
    vi.spyOn(history, 'pushState')
    const go = vi.spyOn(history, 'go').mockImplementation(() => {})
    const back = vi.spyOn(history, 'back').mockImplementation(() => {})
    renderHook(() => useDrawerHistory(true))
    act(() => state().setOpen(true))
    act(() => state().setSidebarOpen(true))
    act(() => state().setOpen(false))
    vi.advanceTimersByTime(100)
    expect(go).toHaveBeenCalledWith(-2)
    expect(back).not.toHaveBeenCalled()
  })

  it('inactive (the panes docked): no level, no entry', () => {
    const pushed = vi.spyOn(history, 'pushState')
    renderHook(() => useDrawerHistory(false))
    act(() => state().setOpen(true))
    expect(pushed).not.toHaveBeenCalled()
    expect(openLayers()).toBe(0)
  })
})
