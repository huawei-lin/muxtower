import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Drawer } from './drawer'
import type { Pull } from './gesture'
import { Pager } from './pager'

// A swipe right in a session pulls the list's drawer in, over a scrim that darkens the page with it. However the
// swipe ends, or if its end is never heard, neither may stay: a phone was left with a grey page and no drawer.

function Phone() {
  const [pull, setPull] = useState<Pull | null>(null)
  const [open, setOpen] = useState(false)
  const [session, setSession] = useState<string | null>('one')
  const [drawn, setDrawn] = useState(1)
  return (
    <>
      <Drawer drawer={session !== null} open={open} onOpenChange={setOpen} onPull={setPull} label="Sessions">
        <p>the list</p>
      </Drawer>
      {session ? (
        <Pager key={session} index={0} pastStart={pull ?? undefined}>
          <p key={drawn}>a message</p>
        </Pager>
      ) : null}
      <button onClick={() => setSession(null)}>back</button>
      <button onClick={() => setSession('two')}>another</button>
      <button onClick={() => setDrawn((n) => n + 1)}>draw again</button>
      <button onClick={() => setOpen(true)}>open</button>
    </>
  )
}

const panel = () => screen.getByText('the list').closest<HTMLElement>('[data-drawer]')!
const scrim = () => panel().previousElementSibling as HTMLElement
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const at = (x: number) => ({ clientX: x, clientY: 300 })
/** A finger on the message, dragged right far enough to darken the page. */
function drag(on = screen.getByText('a message')) {
  fireEvent.touchStart(on, { touches: [at(40)] })
  for (const x of [60, 160, 260]) fireEvent.touchMove(on, { touches: [at(x)] })
  expect(Number(scrim().style.opacity)).toBeGreaterThan(0.5)
  return on
}
const settle = () => act(() => void vi.advanceTimersByTime(2000))
function atRest(open: boolean) {
  settle() // landed, and opened or shut
  settle() // then slid there, done
  for (const el of [panel(), scrim()]) {
    expect([el.style.translate, el.style.opacity, el.style.visibility, el.style.transition]).toEqual(['', '', '', ''])
  }
  expect(scrim()).toHaveClass(open ? 'opacity-100' : 'opacity-0')
  if (open) expect(panel()).not.toHaveClass('-translate-x-full')
  else expect(panel()).toHaveClass('-translate-x-full', 'invisible')
}

beforeEach(() => {
  vi.useFakeTimers()
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get: () => 300 })
})
afterEach(() => {
  delete (HTMLElement.prototype as unknown as Record<string, unknown>).offsetWidth
  vi.useRealTimers()
})

it('let go far enough, it opens', () => {
  render(<Phone />)
  fireEvent.touchEnd(drag(), { changedTouches: [at(260)] })
  atRest(true)
})

it('taken by the system (its own swipe back), it goes back shut, however far and fast it went', () => {
  render(<Phone />)
  fireEvent.touchCancel(drag(), { changedTouches: [at(340)] })
  atRest(false)
})

it('another session shown mid-swipe leaves nothing over it', () => {
  render(<Phone />)
  drag()
  press('another')
  atRest(false)
})

it('Back to the list mid-swipe, then a session again: the drawer is not left part way out', () => {
  render(<Phone />)
  drag()
  press('back')
  press('another')
  atRest(false)
})

it('the message under the finger drawn again: letting go is still heard', () => {
  render(<Phone />)
  const held = drag()
  press('draw again')
  expect(held.isConnected).toBe(false)
  fireEvent.touchEnd(held, { changedTouches: [at(260)] })
  atRest(true)
})

it('opened some other way mid-swipe, it is open all the way', () => {
  render(<Phone />)
  drag()
  press('open')
  atRest(true)
})

it('a second finger does not leave it hanging', () => {
  render(<Phone />)
  const held = drag()
  fireEvent.touchStart(held, { touches: [at(260), at(100)] })
  fireEvent.touchEnd(held, { touches: [at(100)], changedTouches: [at(260)] })
  atRest(true)
})

it('swiped shut with what was touched drawn again, it still closes', () => {
  render(<Phone />)
  press('open')
  const row = document.createElement('span') // a live row of the list
  panel().append(row)
  fireEvent.touchStart(row, { touches: [at(280)] })
  for (const x of [250, 150, 60]) fireEvent.touchMove(row, { touches: [at(x)] })
  row.remove()
  fireEvent.touchEnd(row, { changedTouches: [at(60)] })
  atRest(false)
})
