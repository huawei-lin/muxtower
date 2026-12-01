import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TimeDivider } from './time-divider'

const FULL = 'Tue, Dec 1, 2026, 10:45:12'
afterEach(() => vi.useRealTimers())

describe('TimeDivider', () => {
  it('a mouse resting on a mark opens it in place to the whole time; leaving puts the short one back', () => {
    vi.useFakeTimers()
    const full = vi.fn(() => FULL)
    render(<TimeDivider label="10:45" full={full} />)
    const mark = screen.getByText('10:45')
    fireEvent.pointerEnter(mark, { pointerType: 'mouse' })
    act(() => void vi.advanceTimersByTime(349))
    expect(mark).toHaveTextContent('10:45')
    expect(full).not.toHaveBeenCalled() // made only when opened
    act(() => void vi.advanceTimersByTime(1))
    expect(mark).toHaveTextContent(FULL) // the same element: in place
    fireEvent.pointerLeave(mark, { pointerType: 'mouse' })
    expect(mark).toHaveTextContent('10:45')
  })

  it('a tap opens it and a tap again closes it; Escape closes it too', () => {
    render(<TimeDivider label="Yesterday · 21:14" day full={() => FULL} />)
    const mark = screen.getByText('Yesterday · 21:14')
    const tap = () => {
      fireEvent.pointerDown(mark, { pointerType: 'touch' })
      fireEvent.click(mark)
    }
    tap()
    expect(mark).toHaveTextContent(FULL)
    tap()
    expect(mark).toHaveTextContent('Yesterday · 21:14')
    tap()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(mark).toHaveTextContent('Yesterday · 21:14')
  })

  it('a mouse click does not toggle it: resting does', () => {
    render(<TimeDivider label="10:45" full={() => FULL} />)
    const mark = screen.getByText('10:45')
    fireEvent.pointerDown(mark, { pointerType: 'mouse' })
    fireEvent.click(mark)
    expect(mark).toHaveTextContent('10:45')
  })
})
