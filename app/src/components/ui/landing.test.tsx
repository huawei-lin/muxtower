import { render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { LANDING_MS, land } from './landing'

afterEach(() => vi.useRealTimers())

it('rings the element a search lands on for 1.5 s, scrolled to, its control focused; nothing where there is none', () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const { container } = render(
    <>
      <div data-setting="a.b">
        row <button disabled>off</button> <button>on</button>
      </div>
      <div data-setting="group">no control</div>
    </>,
  )
  const row = container.querySelector('[data-setting="a.b"]') as HTMLElement
  const scrolled = vi.fn()
  row.scrollIntoView = scrolled
  expect(land('a.b')).toBe(true)
  expect(scrolled).toHaveBeenCalledWith(expect.objectContaining({ block: 'center' }))
  expect(row).toHaveAttribute('data-focused')
  expect(document.activeElement).toHaveTextContent('on') // the first control that can take it
  vi.advanceTimersByTime(LANDING_MS - 1)
  expect(row).toHaveAttribute('data-focused')
  vi.advanceTimersByTime(1)
  expect(row).not.toHaveAttribute('data-focused')
  expect(LANDING_MS).toBe(1500)
  expect(land('no.such')).toBe(false)
  // No control: the element itself, out of the tab order.
  const group = container.querySelector('[data-setting="group"]') as HTMLElement
  group.scrollIntoView = vi.fn()
  land('group')
  expect(document.activeElement).toBe(group)
  expect(group.tabIndex).toBe(-1)
})
