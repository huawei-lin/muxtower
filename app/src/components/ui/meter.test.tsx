import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { isRingPress, Meter, Ring, RingMark } from './meter'

it('reads its value out, and none when it is not known', () => {
  render(
    <>
      <Meter value={44} label="5-hour session" />
      <Meter value={null} label="Week, Sonnet" />
      <Meter value={130} tone="danger" label="Over" />
    </>,
  )
  expect(screen.getByRole('meter', { name: '5-hour session' })).toHaveAttribute('aria-valuenow', '44')
  const unknown = screen.getByRole('meter', { name: 'Week, Sonnet' })
  expect(unknown).not.toHaveAttribute('aria-valuenow')
  expect(unknown).toBeEmptyDOMElement()
  // Over the top it fills the track, no more.
  expect((screen.getByRole('meter', { name: 'Over' }).firstChild as HTMLElement).style.width).toBe('100%')
})

it('rings what it holds', () => {
  render(
    <Ring value={82} tone="warning" label="5-hour session">
      82%
    </Ring>,
  )
  const ring = screen.getByRole('meter', { name: '5-hour session' })
  expect(ring).toHaveAttribute('aria-valuenow', '82')
  expect(ring).toHaveTextContent('82%')
})

it('marks a row with a small ring that keeps to the line height and says how full', () => {
  render(<RingMark value={83} tone="warning" label="Context 83% of 400k (approximate)" target />)
  const mark = screen.getByRole('img', { name: 'Context 83% of 400k (approximate)' })
  // The line's height (h-5, 20 px), the 22 px ring spilling over it: a row keeps its height.
  expect(mark).toHaveClass('h-5')
  expect(mark.querySelector('svg')).toHaveClass('size-[22px]')
  expect(mark.querySelectorAll('circle')[1]).toHaveClass('stroke-state-permission-mark')
  expect(isRingPress(mark.querySelector('circle'))).toBe(true)
  expect(isRingPress(document.body)).toBe(false)
})
