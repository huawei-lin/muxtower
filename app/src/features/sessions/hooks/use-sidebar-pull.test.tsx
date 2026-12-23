import { act, fireEvent, render, renderHook } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useDrawerHistory, useLayoutDrawer } from '@/lib/layout-drawer'
import { EDGE_PX, startsPull, startsPullBeside, useSidebarPull } from './use-sidebar-pull'

function List({ over = false }: { over?: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  useSidebarPull(ref, true, over)
  return (
    <div ref={ref} data-testid="list">
      <nav data-own-swipe data-testid="chips">
        chips
      </nav>
      <div data-testid="row">a row</div>
      <div data-swipe-open data-testid="open-row">
        a row showing its actions
      </div>
    </div>
  )
}

function pullSpy() {
  const pull = { move: vi.fn(), end: vi.fn() }
  useLayoutDrawer.setState({ pull })
  return pull
}

const swipe = (el: Element, from: number, to: number) => {
  fireEvent.touchStart(el, { touches: [{ clientX: from, clientY: 100 }] })
  fireEvent.touchMove(el, { touches: [{ clientX: (from + to) / 2, clientY: 101 }] })
  fireEvent.touchMove(el, { touches: [{ clientX: to, clientY: 102 }] })
  fireEvent.touchEnd(el, { changedTouches: [{ clientX: to, clientY: 102 }] })
}

afterEach(() => useLayoutDrawer.setState({ open: false, pull: null, sidebarPull: null }))

describe('where a swipe right may pull the sidebar', () => {
  it('not at the screen’s edge, not on the chip rows, not on a row showing its actions; a row counts', () => {
    const { getByTestId } = render(<List />)
    const root = getByTestId('list')
    expect(startsPull(getByTestId('row'), EDGE_PX - 1, root)).toBe(false) // the system's back
    expect(startsPull(getByTestId('row'), EDGE_PX + 40, root)).toBe(true)
    expect(startsPull(getByTestId('chips'), 120, root)).toBe(false)
    expect(startsPull(getByTestId('open-row'), 120, root)).toBe(false)
  })

  it('a swipe right on the list pulls it with the finger; a swipe left (a row’s actions) does not', () => {
    const pull = pullSpy()
    const { getByTestId } = render(<List />)
    swipe(getByTestId('row'), 60, 200)
    expect(pull.move).toHaveBeenCalled()
    expect(pull.end).toHaveBeenCalledWith(140, expect.any(Number))
    pull.move.mockClear()
    pull.end.mockClear()
    swipe(getByTestId('row'), 200, 60)
    swipe(getByTestId('chips'), 60, 200)
    swipe(getByTestId('row'), 10, 200) // from the edge
    expect(pull.move).not.toHaveBeenCalled()
    expect(pull.end).not.toHaveBeenCalled()
  })
})

describe('the browser’s own scroll, under a swipe', () => {
  const touchMove = (el: Element, x: number, y: number) => fireEvent.touchMove(el, { touches: [{ clientX: x, clientY: y }] })

  it('is held from the very move that tells the swipe: let through, it flings and swallows the next tap', () => {
    pullSpy()
    const { getByTestId } = render(<List />)
    const row = getByTestId('row')
    fireEvent.touchStart(row, { touches: [{ clientX: 60, clientY: 100 }] })
    expect(touchMove(row, 85, 101)).toBe(false) // prevented
    expect(touchMove(row, 110, 102)).toBe(false)
    fireEvent.touchEnd(row, { changedTouches: [{ clientX: 110, clientY: 102 }] })
    fireEvent.touchStart(row, { touches: [{ clientX: 60, clientY: 100 }] })
    expect(touchMove(row, 62, 130)).toBe(true) // a scroll is the browser's
  })
})

describe('on a phone, from the list’s drawer', () => {
  it('a swipe right pulls the sidebar over it (its own pull), not the list’s drawer', () => {
    const list = pullSpy()
    const sidebar = { move: vi.fn(), end: vi.fn() }
    useLayoutDrawer.setState({ sidebarPull: sidebar })
    const { getByTestId } = render(<List over />)
    swipe(getByTestId('row'), 60, 200)
    expect(sidebar.move).toHaveBeenCalled()
    expect(sidebar.end).toHaveBeenCalledWith(140, expect.any(Number))
    expect(list.move).not.toHaveBeenCalled()
  })

  it('a scroll up the list, drifting sideways, pulls nothing', () => {
    const sidebar = { move: vi.fn(), end: vi.fn() }
    useLayoutDrawer.setState({ sidebarPull: sidebar })
    const { getByTestId } = render(<List over />)
    const row = getByTestId('row')
    fireEvent.touchStart(row, { touches: [{ clientX: 100, clientY: 400 }] })
    fireEvent.touchMove(row, { touches: [{ clientX: 106, clientY: 360 }] })
    fireEvent.touchMove(row, { touches: [{ clientX: 130, clientY: 200 }] })
    fireEvent.touchEnd(row, { changedTouches: [{ clientX: 130, clientY: 200 }] })
    expect(sidebar.move).not.toHaveBeenCalled()
    expect(sidebar.end).not.toHaveBeenCalled()
  })
})

describe('while the list slides back into place (a drawer that pushed it just shut)', () => {
  /** The list's left edge where it is now: `left` px right of its place. */
  const at = (el: HTMLElement, left: number) =>
    vi
      .spyOn(el, 'getBoundingClientRect')
      .mockReturnValue({ left, right: left + 360, top: 0, bottom: 800, width: 360, height: 800 } as DOMRect)

  it('a swipe begun left of the list, on the page under it, still pulls the sidebar', () => {
    const sidebar = { move: vi.fn(), end: vi.fn() }
    useLayoutDrawer.setState({ sidebarPull: sidebar })
    const { getByTestId } = render(<List over />)
    at(getByTestId('list'), 288) // just shut: the list still 288 px right
    swipe(document.body, 60, 372)
    expect(sidebar.move).toHaveBeenCalled()
    expect(sidebar.end).toHaveBeenCalledWith(312, expect.any(Number))
  })

  it('not once the list is in place, not from the edge, not on another dialog (an open drawer swipes itself)', () => {
    const sidebar = { move: vi.fn(), end: vi.fn() }
    useLayoutDrawer.setState({ sidebarPull: sidebar })
    const { getByTestId } = render(
      <>
        <List over />
        <div role="dialog" aria-label="Navigation" data-testid="other">
          the sidebar
        </div>
      </>,
    )
    const list = getByTestId('list')
    const other = getByTestId('other')
    at(list, 0)
    swipe(document.body, 60, 300) // in place: the page beside it is not the list
    at(list, 288)
    swipe(document.body, EDGE_PX - 1, 300) // the system's back
    swipe(other, 60, 300)
    expect(sidebar.move).not.toHaveBeenCalled()
    expect(sidebar.end).not.toHaveBeenCalled()
    expect(startsPullBeside(document.body, 60, list)).toBe(true)
    expect(startsPullBeside(other, 60, list)).toBe(false)
    expect(startsPullBeside(document.body, 300, list)).toBe(false) // where the list already is: its own rules
  })

  it('beside the list too, never on what swipes or scrolls sideways itself: the same rules as on the list', () => {
    const sidebar = { move: vi.fn(), end: vi.fn() }
    useLayoutDrawer.setState({ sidebarPull: sidebar })
    const { getByTestId } = render(
      <>
        <List over />
        <nav data-own-swipe data-testid="own">
          chips
        </nav>
        <div data-testid="scroller" style={{ overflowX: 'auto' }}>
          <span data-testid="inside">a wide row, scrolled</span>
        </div>
      </>,
    )
    at(getByTestId('list'), 288)
    const scroller = getByTestId('scroller')
    Object.defineProperties(scroller, { scrollWidth: { value: 900 }, clientWidth: { value: 300 }, scrollLeft: { value: 120 } })
    expect(startsPullBeside(getByTestId('own'), 60, getByTestId('list'))).toBe(false)
    expect(startsPullBeside(getByTestId('inside'), 60, getByTestId('list'))).toBe(false)
    swipe(getByTestId('own'), 60, 300)
    swipe(getByTestId('inside'), 60, 300)
    expect(sidebar.move).not.toHaveBeenCalled()
    swipe(document.body, 60, 300) // the page's shell: still pulls
    expect(sidebar.move).toHaveBeenCalled()
  })
})

describe('Back', () => {
  it('closes the open drawer instead of leaving the page', () => {
    const pushed = vi.spyOn(history, 'pushState')
    act(() => useLayoutDrawer.getState().setOpen(true))
    renderHook(() => useDrawerHistory(true))
    expect(pushed).toHaveBeenCalledOnce() // an entry of the same page, for Back to pop
    act(() => {
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(useLayoutDrawer.getState().open).toBe(false)
    pushed.mockRestore()
  })

  it('closed another way (Esc, a tap outside, a layout picked), takes its entry back', () => {
    vi.useFakeTimers()
    const back = vi.spyOn(history, 'back').mockImplementation(() => {})
    act(() => useLayoutDrawer.getState().setOpen(true))
    renderHook(() => useDrawerHistory(true))
    act(() => useLayoutDrawer.getState().setOpen(false))
    vi.advanceTimersByTime(100)
    expect(back).toHaveBeenCalledOnce()
    back.mockRestore()
    vi.useRealTimers()
  })

  it('no drawer at all (every pane docked): no entry', () => {
    const pushed = vi.spyOn(history, 'pushState')
    act(() => useLayoutDrawer.getState().setOpen(true))
    renderHook(() => useDrawerHistory(false))
    expect(pushed).not.toHaveBeenCalled()
    pushed.mockRestore()
  })
})
