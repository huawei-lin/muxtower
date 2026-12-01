import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { drawerDepth, useDrawerHistory, useLayoutDrawer } from './layout-drawer'

// The phone's two levels: the list's drawer, and the sidebar over it. Each has its own history entry, so Back
// closes one level at a time; closed another way, both entries are taken back at once.
const state = () => useLayoutDrawer.getState()
const popstate = () => act(() => void window.dispatchEvent(new PopStateEvent('popstate')))

beforeEach(() => useLayoutDrawer.setState({ open: false, sidebarOpen: false }))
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
  it('pushes an entry per level, marked; Back closes the sidebar, then the list’s drawer', () => {
    const pushed = vi.spyOn(history, 'pushState')
    renderHook(() => useDrawerHistory(true))
    act(() => state().setOpen(true))
    act(() => state().setSidebarOpen(true))
    expect(pushed).toHaveBeenCalledTimes(2)
    expect(pushed.mock.calls.map(([s]) => (s as Record<string, unknown>).muxtowerDrawer)).toEqual([1, 2])
    popstate()
    expect(state()).toMatchObject({ open: true, sidebarOpen: false })
    popstate()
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

  it('the sidebar closed by Esc or a swipe: its entry alone taken back, and that popstate closes nothing more', () => {
    vi.useFakeTimers()
    vi.spyOn(history, 'pushState')
    const back = vi.spyOn(history, 'back').mockImplementation(() => {})
    renderHook(() => useDrawerHistory(true))
    act(() => state().setOpen(true))
    act(() => state().setSidebarOpen(true))
    act(() => state().setSidebarOpen(false))
    vi.advanceTimersByTime(100)
    expect(back).toHaveBeenCalledOnce()
    popstate() // the browser's answer to that back
    expect(state().open).toBe(true) // the list's drawer stays
  })

  it('closed by a link followed inside a drawer: nothing taken back (the router replaces the entry)', () => {
    vi.useFakeTimers()
    vi.spyOn(history, 'pushState')
    const back = vi.spyOn(history, 'back').mockImplementation(() => {})
    const go = vi.spyOn(history, 'go').mockImplementation(() => {})
    const drawer = document.createElement('div')
    drawer.setAttribute('data-drawer', '')
    drawer.innerHTML = '<a href="#/?view=archived">Archived</a>'
    document.body.append(drawer)
    renderHook(() => useDrawerHistory(true))
    act(() => state().setOpen(true))
    act(() => state().setSidebarOpen(true))
    act(() => {
      drawer.querySelector('a')!.addEventListener('click', (e) => e.preventDefault())
      drawer.querySelector('a')!.click()
      state().setOpen(false)
    })
    vi.advanceTimersByTime(100)
    expect(back).not.toHaveBeenCalled()
    expect(go).not.toHaveBeenCalled()
    drawer.remove()
  })

  it('Back onto a level’s entry left behind, with no drawer open: stepped over', () => {
    const back = vi.spyOn(history, 'back').mockImplementation(() => {})
    renderHook(() => useDrawerHistory(true))
    vi.spyOn(history, 'state', 'get').mockReturnValue({ muxtowerDrawer: 1 })
    popstate()
    expect(back).toHaveBeenCalledOnce()
  })
})
