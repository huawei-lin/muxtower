import { act, render, screen, waitFor } from '@testing-library/react'
import { createRef, useCallback, useRef, type Ref } from 'react'
import { expect, it, vi } from 'vitest'
import { Virtualizer } from '@tanstack/react-virtual'
import { JUMP_FRAMES, VirtualRows, WHOLE_UNDER, type VirtualRowsHandle } from './virtual-rows'

function List({ count, keep }: { count: number; keep?: number[] }) {
  const scroller = useRef<HTMLDivElement>(null)
  return (
    <div ref={scroller} data-testid="scroller" style={{ height: 600, overflowY: 'auto' }}>
      <VirtualRows
        scroller={scroller}
        count={count}
        keyOf={(i) => `r${i}`}
        estimate={() => 50}
        keep={keep}
        render={(i) => <p data-row={i}>Row {i}</p>}
      />
    </div>
  )
}

function FollowingList({
  count,
  keep,
  onReachEnd,
  first = 0,
  rowHeight = 50,
  following = true,
  handle,
}: {
  count: number
  keep?: number[]
  onReachEnd?: () => void
  first?: number
  rowHeight?: number
  following?: boolean
  handle?: Ref<VirtualRowsHandle>
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const attach = useCallback((el: HTMLDivElement | null) => {
    scroller.current = el
    if (!el) return
    // jsdom does not lay out the list or clamp scroll writes.
    const height = () => parseFloat((el.firstElementChild as HTMLElement).style.height)
    let top = 0
    Object.defineProperties(el, {
      clientHeight: { value: 600 },
      offsetHeight: { value: 600 },
      scrollHeight: { get: height },
      scrollTop: {
        get: () => Math.min(top, height() - 600),
        set: (value: number) => (top = Math.min(value, height() - 600)),
      },
      scrollTo: { value: ({ top }: ScrollToOptions) => (el.scrollTop = top ?? 0) },
    })
  }, [])
  return (
    <div ref={attach} data-testid="scroller">
      <VirtualRows
        scroller={scroller}
        count={count}
        keyOf={(i) => `r${first + i}`}
        estimate={() => rowHeight}
        atEnd
        endSlack={24}
        keep={keep}
        onReachEnd={onReachEnd}
        follow={() => following}
        handle={handle}
        render={(i) => <p>Row {first + i}</p>}
      />
    </div>
  )
}

/** A resize observer the test delivers to, as the browser would after a frame's layout. */
function stubResizeObserver() {
  // Each element observed, and its observer's callback (the virtualiser has one for rows, one for the scroller).
  const observers = new Map<Element, (entries: ResizeObserverEntry[]) => void>()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      private readonly deliver: (entries: ResizeObserverEntry[]) => void
      constructor(callback: ResizeObserverCallback) {
        this.deliver = (entries) => callback(entries, this as unknown as ResizeObserver)
      }
      observe(el: Element) {
        observers.set(el, this.deliver)
      }
      unobserve(el: Element) {
        observers.delete(el)
      }
      disconnect() {}
    },
  )
  const entry = (target: Element, height: number): ResizeObserverEntry => {
    const size = [{ blockSize: height, inlineSize: 400 }]
    return {
      target,
      borderBoxSize: size,
      contentBoxSize: size,
      devicePixelContentBoxSize: size,
      contentRect: new DOMRect(0, 0, 400, height),
    }
  }
  return {
    /** Reports `rows` (every row observed, by default) at `height`, in one delivery. */
    measure(height: number, rows: Element[] = [...observers.keys()].filter((el) => el.hasAttribute('data-index'))) {
      const shown = rows.filter((row) => observers.has(row))
      if (shown.length) act(() => observers.get(shown[0]!)!(shown.map((row) => entry(row, height))))
    },
  }
}

/** A list scrolled by the reader (so rows drawn now wait for the resize observer to be measured), and a
 *  jump asked for to a row far from the view. */
function heldJump(target: number) {
  const handle = createRef<VirtualRowsHandle>()
  const view = render(<FollowingList count={400} handle={handle} following={false} />)
  view.rerender(<FollowingList count={400} handle={handle} following={false} />)
  const el = screen.getByTestId('scroller')
  el.scrollTop -= 1000
  act(() => el.dispatchEvent(new Event('scroll')))
  const before = el.scrollTop
  act(() => handle.current!.scrollToIndex(target, 'start'))
  expect(el.scrollTop).toBe(before) // held: its rows are drawn, not yet measured
  return { handle, el, before, rerender: view.rerender }
}
const rowTop = (el: HTMLElement, text: string) =>
  parseFloat(screen.getByText(text).parentElement!.style.transform.slice('translateY('.length)) - el.scrollTop

it('preserves a scroll away from the end when a render beats its scroll event', () => {
  const { rerender } = render(<FollowingList count={500} />)
  const el = screen.getByTestId('scroller')
  el.scrollTop = el.scrollHeight
  act(() => el.dispatchEvent(new Event('scroll')))

  rerender(<FollowingList count={501} />)
  expect(el.scrollTop).toBe(el.scrollHeight - el.clientHeight)

  el.scrollTop = 0
  rerender(<FollowingList count={502} />)
  expect(el.scrollTop).toBe(0)

  act(() => el.dispatchEvent(new Event('scroll')))
  expect(screen.getByText('Row 0')).toBeInTheDocument()

  el.scrollTop = el.scrollHeight
  rerender(<FollowingList count={503} />)
  expect(el.scrollTop).toBe(el.scrollHeight - el.clientHeight)

  rerender(<FollowingList count={500} />)
  expect(el.scrollTop).toBe(el.scrollHeight - el.clientHeight)
})

it('reports a return to within ten pixels of the end without closing the gap on layout', () => {
  const reached = vi.fn()
  const { rerender } = render(<FollowingList count={500} onReachEnd={reached} />)
  const el = screen.getByTestId('scroller')
  rerender(<FollowingList count={500} onReachEnd={reached} />)
  el.scrollTop -= 100
  act(() => el.dispatchEvent(new Event('scroll')))
  expect(reached).not.toHaveBeenCalled()

  el.scrollTop = el.scrollHeight - el.clientHeight - 10
  act(() => el.dispatchEvent(new Event('scroll')))
  expect(reached).toHaveBeenCalledOnce()
  rerender(<FollowingList count={500} onReachEnd={reached} />)
  expect(el.scrollHeight - el.clientHeight - el.scrollTop).toBe(10)
})

it('keeps the visible row in place when two estimated rows above it measure before a scroll event', () => {
  const observed = new Map<Element, (entries: ResizeObserverEntry[]) => void>()
  class TestResizeObserver {
    private readonly callback: ResizeObserverCallback

    constructor(callback: ResizeObserverCallback) {
      this.callback = callback
    }

    observe(el: Element) {
      observed.set(el, (entries) => this.callback(entries, this))
    }
    unobserve(el: Element) {
      observed.delete(el)
    }
    disconnect() {}
  }
  vi.stubGlobal('ResizeObserver', TestResizeObserver)
  try {
    const keep = [10, 11]
    const { rerender } = render(<FollowingList count={500} keep={keep} />)
    rerender(<FollowingList count={500} keep={keep} />)
    const el = screen.getByTestId('scroller')
    el.scrollTop = 10_000
    act(() => el.dispatchEvent(new Event('scroll')))

    const row = (i: number) => el.querySelector<HTMLElement>(`[data-index="${i}"]`)!
    const screenTop = () => parseFloat(row(162).style.transform.slice('translateY('.length)) - el.scrollTop
    // Scroll up, then deliver the first real measurements before the browser reports the new position.
    el.scrollTop -= 30
    const top = screenTop()
    const size = [{ blockSize: 90, inlineSize: 400 }]
    const entries: ResizeObserverEntry[] = [row(10), row(11)].map((target) => ({
      target,
      borderBoxSize: size,
      contentBoxSize: size,
      devicePixelContentBoxSize: size,
      contentRect: new DOMRect(0, 0, 400, 90),
    }))
    act(() => observed.get(row(10))!(entries))
    expect(screenTop()).toBe(top)

    act(() => el.dispatchEvent(new Event('scroll')))
    expect(screenTop()).toBe(top)
  } finally {
    vi.unstubAllGlobals()
  }
})

it('adds a scroll the virtualiser was told of with no scroll event (after scrolling stopped) to no later write', () => {
  vi.useFakeTimers()
  const observed = new Map<Element, (entries: ResizeObserverEntry[]) => void>()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      private readonly callback: ResizeObserverCallback
      constructor(callback: ResizeObserverCallback) {
        this.callback = callback
      }
      observe(el: Element) {
        observed.set(el, (entries) => this.callback(entries, this as unknown as ResizeObserver))
      }
      unobserve(el: Element) {
        observed.delete(el)
      }
      disconnect() {}
    },
  )
  try {
    const { rerender } = render(<FollowingList count={500} />)
    rerender(<FollowingList count={500} />)
    const el = screen.getByTestId('scroller')
    const fromEnd = () => el.scrollHeight - el.clientHeight - el.scrollTop
    act(() => el.dispatchEvent(new Event('scroll')))
    expect(fromEnd()).toBe(0)
    // The reader scrolls 10 px up; before its scroll event, the end of scrolling is reported, read from the
    // scroller.
    el.scrollTop -= 10
    act(() => void vi.advanceTimersByTime(200))
    // A row above the view is measured taller: the view is corrected by that, and only that.
    const row = el.querySelector<HTMLElement>('[data-index]')!
    const size = [{ blockSize: 90, inlineSize: 400 }]
    act(() =>
      observed.get(row)!([
        {
          target: row,
          borderBoxSize: size,
          contentBoxSize: size,
          devicePixelContentBoxSize: size,
          contentRect: new DOMRect(0, 0, 400, 90),
        },
      ]),
    )
    expect(fromEnd()).toBe(10)
  } finally {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  }
})

it('keeps the visible row in place when an append drops the first row before the scroll event', () => {
  const { rerender } = render(<FollowingList count={400} rowHeight={300} />)
  rerender(<FollowingList count={400} rowHeight={300} />)
  const el = screen.getByTestId('scroller')
  el.scrollTop = 62_350
  act(() => el.dispatchEvent(new Event('scroll')))

  const screenTop = () => parseFloat(screen.getByText('Row 200').parentElement!.style.transform.slice('translateY('.length)) - el.scrollTop
  el.scrollTop += 30
  const top = screenTop()
  rerender(<FollowingList count={400} rowHeight={300} first={1} />)
  expect(screenTop()).toBe(top)
})

it('follows new content after a search scrolls to the end', () => {
  const sizes = stubResizeObserver()
  const handle = createRef<VirtualRowsHandle>()
  const { rerender } = render(<FollowingList count={400} handle={handle} />)
  rerender(<FollowingList count={400} handle={handle} />)
  const el = screen.getByTestId('scroller')
  const top = el.scrollHeight - el.clientHeight
  el.scrollTop = top - 100
  act(() => el.dispatchEvent(new Event('scroll')))
  rerender(<FollowingList count={400} handle={handle} following={false} />)
  act(() => handle.current!.scrollToIndex(399, 'center'))
  sizes.measure(50) // the rows drawn while scrolling, measured: the jump is written
  expect(el.scrollTop).toBe(top)
  act(() => el.dispatchEvent(new Event('scroll')))

  rerender(<FollowingList count={401} handle={handle} />)
  expect(handle.current!.followEnd()).toBe(true)
  expect(el.scrollTop).toBe(el.scrollHeight - el.clientHeight)
  vi.unstubAllGlobals()
})

it('holds a jump until its rows are measured, then lands it once at their sizes', () => {
  const sizes = stubResizeObserver()
  try {
    const { el } = heldJump(100)
    sizes.measure(80)
    expect(rowTop(el, 'Row 100')).toBe(0) // at the view's top, as asked
  } finally {
    vi.unstubAllGlobals()
  }
})

it('keeps a held jump on its row when history loads above it', () => {
  const sizes = stubResizeObserver()
  try {
    const { handle, el, rerender } = heldJump(100)
    // 50 earlier rows arrive: the row asked for is now the 150th.
    rerender(<FollowingList count={450} first={-50} handle={handle} following={false} />)
    sizes.measure(50)
    expect(rowTop(el, 'Row 100')).toBe(0)
  } finally {
    vi.unstubAllGlobals()
  }
})

it('drops a held jump whose row is gone', () => {
  const sizes = stubResizeObserver()
  try {
    const { handle, el, rerender } = heldJump(100)
    // The first 200 rows go: the view stays on what it showed, and nothing jumps.
    const shown = el.querySelector<HTMLElement>('[data-index]:last-child')!.textContent!
    const top = rowTop(el, shown)
    rerender(<FollowingList count={300} first={200} handle={handle} following={false} />)
    sizes.measure(50)
    expect(rowTop(el, shown)).toBe(top)
    expect(screen.queryByText('Row 100')).toBeNull()
  } finally {
    vi.unstubAllGlobals()
  }
})

it(`lands a held jump after ${JUMP_FRAMES} frames, at the sizes then known, if its rows never measure`, () => {
  stubResizeObserver()
  vi.useFakeTimers()
  try {
    const { el } = heldJump(100)
    act(() => void vi.advanceTimersByTime(16 * (JUMP_FRAMES - 2)))
    expect(screen.getByText('Row 100')).toBeInTheDocument()
    expect(rowTop(el, 'Row 100')).not.toBe(0) // still waiting
    act(() => void vi.advanceTimersByTime(16 * 4))
    expect(rowTop(el, 'Row 100')).toBe(0)
  } finally {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  }
})

it('reads measured sizes from the virtualiser under the rows’ keys (TanStack’s itemSizeCache)', () => {
  // VirtualRows reads `itemSizeCache`, which TanStack does not document: an upgrade that changes it fails here.
  const v = new Virtualizer<HTMLElement, HTMLElement>({
    count: 10,
    getScrollElement: () => null,
    estimateSize: () => 50,
    getItemKey: (i) => `k${i}`,
    scrollToFn: () => {},
    observeElementRect: () => {},
    observeElementOffset: () => {},
  })
  v.resizeItem(3, 80)
  expect(v.itemSizeCache.get('k3')).toBe(80)
  expect(v.itemSizeCache.has('k4')).toBe(false)
  expect(v.itemSizeCache.has(3)).toBe(false)
})

const drawn = () => [...document.querySelectorAll<HTMLElement>('[data-row]')].map((el) => Number(el.dataset.row))

it('draws a short list whole once first painted, what is in view first', async () => {
  render(<List count={WHOLE_UNDER - 1} />)
  expect(drawn().length).toBeLessThan(WHOLE_UNDER - 1)
  await waitFor(() => expect(drawn()).toHaveLength(WHOLE_UNDER - 1))
})

it('draws a long one only around what is in view, and the rows it is asked to keep', () => {
  render(<List count={500} keep={[420]} />)
  const rows = drawn()
  expect(rows.length).toBeLessThan(60)
  expect(rows).toContain(0)
  expect(rows).toContain(420)
  expect(rows).not.toContain(300)
})

it('keeps the rows a selection covers drawn', () => {
  const { rerender } = render(<List count={500} />)
  const first = screen.getByText('Row 1').firstChild!
  const last = screen.getByText('Row 5').firstChild!
  act(() => {
    document.getSelection()!.setBaseAndExtent(first, 0, last, 3)
    document.dispatchEvent(new Event('selectionchange'))
  })
  rerender(<List count={500} keep={[450]} />)
  for (const i of [1, 2, 3, 4, 5, 450]) expect(drawn()).toContain(i)
  act(() => {
    document.getSelection()!.removeAllRanges()
    document.dispatchEvent(new Event('selectionchange'))
  })
  expect(drawn()).not.toContain(450 + 1)
})
