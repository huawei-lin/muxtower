import { act, fireEvent, render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TimeCard } from './time-card'

const AT = '2026-12-01T10:31:38Z'

/** A scroller 400 px tall with two messages: rows at `tops` (in its content), 50 px tall, 300 px wide. */
function Log({ scrollTop = 0 }: { scrollTop?: number }) {
  const scroller = useRef<HTMLDivElement>(null)
  return (
    <div ref={scroller} data-testid="log" data-scroll={scrollTop}>
      <div data-testid="first" data-time={AT} data-top="0">
        first <a href="#x">a link</a>
      </div>
      <div data-testid="second" data-time={AT} data-time-side="end" data-top="100">
        second
      </div>
      <TimeCard scroller={scroller} describe={(at) => `at ${at}`} />
    </div>
  )
}

/** jsdom lays nothing out: each box from its data-top, moved up by the log's scrollTop. */
function layout() {
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const log = document.querySelector<HTMLElement>('[data-testid="log"]')!
    if (this === log) return DOMRect.fromRect({ x: 0, y: 0, width: 300, height: 400 })
    const top = Number((this as HTMLElement).dataset.top ?? 0)
    return DOMRect.fromRect({ x: 0, y: top - log.scrollTop, width: 300, height: 50 })
  })
  const log = screen.getByTestId('log')
  Object.defineProperty(log, 'clientHeight', { value: 400, configurable: true })
  return log
}

afterEach(() => vi.restoreAllMocks())

const card = () => document.querySelector<HTMLElement>('[data-time-card]')

describe('TimeCard', () => {
  it('a resting mouse shows nothing; a click shows the time, a second click hides it', () => {
    vi.useFakeTimers()
    render(<Log />)
    layout()
    const second = screen.getByTestId('second')
    fireEvent.pointerOver(second, { pointerType: 'mouse' })
    act(() => void vi.advanceTimersByTime(2000))
    expect(card()).toBeNull()
    fireEvent.pointerDown(second, { pointerType: 'mouse' })
    fireEvent.click(second, { detail: 1 })
    expect(card()).toHaveTextContent(`at ${AT}`)
    expect(second).toHaveAttribute('aria-describedby', card()!.id)
    fireEvent.pointerDown(second, { pointerType: 'mouse' })
    fireEvent.click(second, { detail: 1 })
    expect(card()).toBeNull()
    vi.useRealTimers()
  })

  it('sits in the gap above its message, on none of its text; at the top of the view, in the gap below', () => {
    render(<Log />)
    layout()
    fireEvent.click(screen.getByTestId('second'), { detail: 1 })
    expect(card()!.style.top).toBe('88px') // 12 px over the message's top at 100: in the gap between rows
    expect(card()!.style.right).toBe('calc(100% - 300px)') // a prompt's, at the right
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(card()).toBeNull()
    fireEvent.click(screen.getByTestId('first'), { detail: 1 })
    expect(card()!.style.top).toBe('50px') // under it: no room above the first
  })

  it('nothing for a click on a link, a double click, or a click ending a selection', () => {
    render(<Log />)
    layout()
    fireEvent.click(screen.getByText('a link'), { detail: 1 })
    expect(card()).toBeNull()
    fireEvent.click(screen.getByTestId('second'), { detail: 2 })
    expect(card()).toBeNull()
    vi.spyOn(document, 'getSelection').mockReturnValue({ isCollapsed: false } as Selection)
    fireEvent.click(screen.getByTestId('second'), { detail: 1 })
    expect(card()).toBeNull()
  })

  it('a scroll that moves its message puts it away; one that keeps it in place does not', () => {
    render(<Log />)
    const log = layout()
    const second = screen.getByTestId('second')
    fireEvent.click(second, { detail: 1 })
    // The list keeps its rows in place as it measures them: scrollTop and the row's place move together.
    log.scrollTop = 20
    second.dataset.top = '120'
    fireEvent.scroll(log)
    expect(card()!.style.top).toBe('108px')
    log.scrollTop = 80 // the owner scrolls
    fireEvent.scroll(log)
    expect(card()).toBeNull()
  })
})
