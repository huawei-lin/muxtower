import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Drawer, DrawerContent } from './drawer'
import { EDGE_PX, type Pull } from './gesture'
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

it('re-opened while a close-swipe landing is still in flight clears stale negative translate immediately', () => {
  render(<Phone />)
  press('open')
  fireEvent.touchStart(panel(), { touches: [at(280)] })
  for (const x of [250, 150, 60]) fireEvent.touchMove(panel(), { touches: [at(x)] })
  fireEvent.touchEnd(panel(), { changedTouches: [at(60)] })
  // Advance one frame so `afterFrame(() => closing())` runs, while the close landing timer is still pending.
  act(() => void vi.advanceTimersByTime(32))
  expect(panel().style.translate).toBe('-300px')
  press('open')
  // Immediately cleared on re-open — never stuck off-screen behind the scrim.
  expect(panel().style.translate).toBe('')
  atRest(true)
})

it('app backgrounded mid-pull clears inline translate and scrim opacity', () => {
  render(<Phone />)
  drag()
  expect(panel().style.translate).not.toBe('')
  Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'))
  })
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
  expect(panel().style.translate).toBe('')
  expect(scrim().style.opacity).toBe('')
  expect(panel()).toHaveClass('pointer-events-none')
})

it('on iOS, DrawerContent mounts on first reveal instead of staying hidden inside Activity', () => {
  const origUA = Object.getOwnPropertyDescriptor(navigator, 'userAgent')
  Object.defineProperty(navigator, 'userAgent', {
    value: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15',
    configurable: true,
  })
  function IosDrawer() {
    const [open, setOpen] = useState(false)
    return (
      <>
        <Drawer drawer open={open} onOpenChange={setOpen} label="Sessions">
          <DrawerContent>
            <p>ios list</p>
          </DrawerContent>
        </Drawer>
        <button onClick={() => setOpen(true)}>open ios</button>
      </>
    )
  }
  try {
    render(<IosDrawer />)
    expect(screen.queryByText('ios list')).toBeNull()
    press('open ios')
    expect(screen.getByText('ios list')).toBeInTheDocument()
    const drawerEl = screen.getByText('ios list').closest<HTMLElement>('[data-drawer]')!
    expect(drawerEl.style.transform).toBe('translateZ(0)')
    act(() => void vi.advanceTimersByTime(32))
    expect(drawerEl.style.transform).toBe('')
  } finally {
    if (origUA) Object.defineProperty(navigator, 'userAgent', origUA)
  }
})

function withIosUserAgent(fn: () => void) {
  const origUA = Object.getOwnPropertyDescriptor(navigator, 'userAgent')
  Object.defineProperty(navigator, 'userAgent', {
    value: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15',
    configurable: true,
  })
  try {
    fn()
  } finally {
    if (origUA) Object.defineProperty(navigator, 'userAgent', origUA)
  }
}

it('on iOS, a left-edge swipe on Pager calls preventDefault on touchstart to suppress native back-swipe and pulls the drawer cleanly', () => {
  withIosUserAgent(() => {
    render(<Phone />)
    const msg = screen.getByText('a message')
    const start = new Event('touchstart', { bubbles: true, cancelable: true })
    Object.defineProperty(start, 'touches', { value: [at(6)] })
    msg.dispatchEvent(start)
    expect(start.defaultPrevented).toBe(true)
    for (const x of [30, 140, 260]) fireEvent.touchMove(msg, { touches: [at(x)] })
    expect(Number(scrim().style.opacity)).toBeGreaterThan(0.5)
    fireEvent.touchEnd(msg, { changedTouches: [at(260)] })
    atRest(true)
  })
})

it('on iOS, touches away from the left edge do not preventDefault on touchstart and still pull the drawer', () => {
  withIosUserAgent(() => {
    render(<Phone />)
    const msg = screen.getByText('a message')
    const start = new Event('touchstart', { bubbles: true, cancelable: true })
    Object.defineProperty(start, 'touches', { value: [at(EDGE_PX + 12)] })
    msg.dispatchEvent(start)
    expect(start.defaultPrevented).toBe(false)
    for (const x of [EDGE_PX + 32, EDGE_PX + 140, EDGE_PX + 240]) fireEvent.touchMove(msg, { touches: [at(x)] })
    fireEvent.touchEnd(msg, { changedTouches: [at(EDGE_PX + 240)] })
    atRest(true)
  })
})

it('on iOS, a left-edge touch on an interactive control neither blocks click nor double-slides the drawer', () => {
  withIosUserAgent(() => {
    const pull = { move: vi.fn(), end: vi.fn() }
    render(
      <Pager index={0} pastStart={pull} label="Views">
        <a href="https://example.com">edge link</a>
      </Pager>,
    )
    const link = screen.getByText('edge link')
    const start = new Event('touchstart', { bubbles: true, cancelable: true })
    Object.defineProperty(start, 'touches', { value: [at(12)] })
    link.dispatchEvent(start)
    expect(start.defaultPrevented).toBe(false)
    for (const x of [40, 140, 240]) fireEvent.touchMove(link, { touches: [at(x)] })
    fireEvent.touchEnd(link, { changedTouches: [at(240)] })
    expect(pull.move).not.toHaveBeenCalled()
    expect(pull.end).not.toHaveBeenCalled()
  })
})

it('on iOS, a left-edge swipe on page 1 suppresses native back-swipe and turns back to page 0', () => {
  withIosUserAgent(() => {
    const onIndexChange = vi.fn()
    render(
      <Pager index={1} onIndexChange={onIndexChange} label="Views">
        <p>Conversation</p>
        <p>Terminal</p>
      </Pager>,
    )
    const pager = screen.getByRole('region', { name: 'Views' })
    Object.defineProperty(pager, 'clientWidth', { value: 360 })
    const term = screen.getByText('Terminal')
    const start = new Event('touchstart', { bubbles: true, cancelable: true })
    Object.defineProperty(start, 'touches', { value: [at(8)] })
    term.dispatchEvent(start)
    expect(start.defaultPrevented).toBe(true)
    for (const x of [30, 150, 260]) fireEvent.touchMove(term, { touches: [at(x)] })
    fireEvent.touchEnd(term, { changedTouches: [at(260)] })
    expect(onIndexChange).toHaveBeenCalledWith(0)
  })
})

it('on iOS, a left-edge touch when Pager has nowhere to swipe right yields to the system without preventDefault', () => {
  withIosUserAgent(() => {
    render(
      <Pager index={0} label="Views">
        <p>Only page</p>
      </Pager>,
    )
    const page = screen.getByText('Only page')
    const start = new Event('touchstart', { bubbles: true, cancelable: true })
    Object.defineProperty(start, 'touches', { value: [at(8)] })
    page.dispatchEvent(start)
    expect(start.defaultPrevented).toBe(false)
  })
})
