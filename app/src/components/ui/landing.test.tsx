import { render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { LANDING_MS, land } from './landing'

afterEach(() => vi.useRealTimers())

it('rings the element a search lands on for 1.5 s, scrolled to; nothing where there is none', () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const { container } = render(<div data-setting="a.b">row</div>)
  const row = container.querySelector('[data-setting="a.b"]') as HTMLElement
  const scrolled = vi.fn()
  row.scrollIntoView = scrolled
  expect(land('a.b')).toBeTypeOf('function')
  expect(scrolled).toHaveBeenCalledWith(expect.objectContaining({ block: 'center' }))
  expect(row).toHaveAttribute('data-focused')
  vi.advanceTimersByTime(LANDING_MS - 1)
  expect(row).toHaveAttribute('data-focused')
  vi.advanceTimersByTime(1)
  expect(row).not.toHaveAttribute('data-focused')
  expect(LANDING_MS).toBe(1500)
  expect(land('no.such')).toBe(false)
})
