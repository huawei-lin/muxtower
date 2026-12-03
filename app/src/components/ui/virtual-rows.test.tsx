import { act, render, screen } from '@testing-library/react'
import { useCallback, useRef } from 'react'
import { expect, it } from 'vitest'
import { VirtualRows, WHOLE_UNDER } from './virtual-rows'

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

function FollowingList({ count }: { count: number }) {
  const scroller = useRef<HTMLDivElement>(null)
  const attach = useCallback((el: HTMLDivElement | null) => {
    scroller.current = el
    if (!el) return
    // jsdom does not lay out the list or clamp scroll writes.
    const height = () => parseFloat((el.firstElementChild as HTMLElement).style.height)
    let top = 0
    Object.defineProperties(el, {
      clientHeight: { value: 600 },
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
        keyOf={(i) => `r${i}`}
        estimate={() => 50}
        atEnd
        follow={() => true}
        render={(i) => <p>Row {i}</p>}
      />
    </div>
  )
}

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

const drawn = () => [...document.querySelectorAll<HTMLElement>('[data-row]')].map((el) => Number(el.dataset.row))

it('draws a short list whole', () => {
  render(<List count={WHOLE_UNDER - 1} />)
  expect(drawn()).toHaveLength(WHOLE_UNDER - 1)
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
