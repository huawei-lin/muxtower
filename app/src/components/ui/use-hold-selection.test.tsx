import { act, cleanup, render } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { HOLD_AFTER_MS, useHoldSelection } from './use-hold-selection'

// jsdom lays nothing out: the scroller's geometry is played here. Its top is 50 px down the screen, its
// content 1000 px tall with the selected text 900 px into it; a scrollTop past the end is clamped, as a
// browser does when the box grows.
const KEYBOARD = 340
const g = { top: 50, height: 300, content: 1000, text: 900, scrollTop: 0 }
let observers: (() => void)[] = []
let viewport: EventTarget & { height: number; offsetTop: number }
let now = 0

class FakeResizeObserver {
  cb: () => void
  constructor(cb: () => void) {
    this.cb = cb
  }
  observe() {
    observers.push(this.cb)
  }
  disconnect() {
    observers = observers.filter((cb) => cb !== this.cb)
  }
}

const late = vi.fn()

function Scroller() {
  const ref = useRef<HTMLDivElement>(null)
  useHoldSelection(ref, late)
  return (
    <div ref={ref} data-testid="scroller">
      <p>The usage endpoint already returns daily totals.</p>
    </div>
  )
}

function setup() {
  const { getByTestId } = render(<Scroller />)
  const el = getByTestId('scroller')
  const slack = () => parseFloat(el.style.paddingBottom) || 0
  const max = () => g.content + slack() - g.height
  Object.defineProperties(el, {
    clientHeight: { get: () => g.height },
    scrollHeight: { get: () => g.content + slack() },
    scrollTop: {
      get: () => g.scrollTop,
      set: (v: number) => (g.scrollTop = Math.max(0, Math.min(v, max()))),
    },
  })
  el.getBoundingClientRect = () => new DOMRect(0, g.top, 360, g.height)
  Range.prototype.getBoundingClientRect = () => new DOMRect(12, g.top + g.text - g.scrollTop, 60, 20)
  const text = el.querySelector('p')!.firstChild!
  return {
    el,
    slack,
    /** Where the selected text is on screen. */
    at: () => g.top + g.text - g.scrollTop,
    select() {
      document.getSelection()!.setBaseAndExtent(text, 0, text, 9)
      document.dispatchEvent(new Event('selectionchange'))
    },
    unselect() {
      document.getSelection()!.removeAllRanges()
      document.dispatchEvent(new Event('selectionchange'))
    },
    /** The keyboard comes up or goes down: the page (and the scroller) resized by it, as Chrome on Android
     *  does, the browser's clamp first, then the visual viewport's resize and the scroller's observers. */
    keyboard(up: boolean) {
      g.height += up ? -KEYBOARD : KEYBOARD
      el.scrollTop = g.scrollTop
      viewport.height += up ? -KEYBOARD : KEYBOARD
      act(() => {
        viewport.dispatchEvent(new Event('resize'))
        for (const cb of observers) cb()
      })
    },
    scrollTo(top: number) {
      el.scrollTop = top
      el.dispatchEvent(new Event('scroll'))
    },
  }
}

beforeEach(() => {
  Object.assign(g, { height: 300, text: 900, scrollTop: 0 })
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  now = 0
  late.mockClear()
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  viewport = Object.assign(new EventTarget(), { height: 600, offsetTop: 0 })
  Object.defineProperty(window, 'visualViewport', { value: viewport, configurable: true })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  observers = []
  document.getSelection()?.removeAllRanges()
})

describe('useHoldSelection', () => {
  it('keeps the selection where it is as the keyboard goes down at the conversation’s end', () => {
    const s = setup()
    s.scrollTo(700) // the end, reading the latest
    s.select()
    expect(s.at()).toBe(250)

    s.keyboard(false)

    expect(s.at()).toBe(250) // the browser alone puts it at 590
    expect(s.slack()).toBe(KEYBOARD) // the room it took below the content
  })

  it('keeps the quoted text there as Reply brings the keyboard back, and gives the slack up', () => {
    const s = setup()
    s.scrollTo(700)
    s.select()
    s.keyboard(false)

    s.unselect() // Reply: the selection goes, the message box takes the focus
    s.keyboard(true)

    expect(s.at()).toBe(250)
    expect(s.slack()).toBe(0)
  })

  it('brings text selected low on the screen into view as the keyboard comes up', () => {
    g.height += KEYBOARD // the keyboard down
    const s = setup()
    s.scrollTo(360)
    s.select()
    expect(s.at()).toBe(590)

    s.unselect()
    s.keyboard(true)

    expect(s.at() + 20).toBeLessThanOrEqual(g.top + g.height) // its bottom inside the smaller box
    expect(s.at()).toBe(g.top + g.height - 20)
  })

  it('brings it into view however late the keyboard comes up', () => {
    g.height += KEYBOARD
    const s = setup()
    s.scrollTo(360)
    s.select()
    s.unselect()
    now += 10 * HOLD_AFTER_MS
    document.dispatchEvent(new Event('selectionchange')) // the message box's own, as it takes the focus

    s.keyboard(true)

    expect(s.at()).toBe(g.top + g.height - 20)
  })

  it('leaves a late keyboard alone once the reader has scrolled', () => {
    g.height += KEYBOARD
    const s = setup()
    s.scrollTo(360)
    s.select()
    s.unselect()
    now += HOLD_AFTER_MS + 1
    s.scrollTo(300)

    s.keyboard(true)

    expect(g.scrollTop).toBe(300)
  })

  it('leaves a late keyboard alone once the reader has pressed elsewhere, but not in the field they write in', () => {
    const field = document.body.appendChild(document.createElement('textarea'))
    for (const [target, brought] of [
      [field, true],
      [document.body, false],
    ] as const) {
      Object.assign(g, { height: 300 + KEYBOARD, scrollTop: 0 })
      const s = setup()
      s.scrollTo(360)
      s.select()
      s.unselect()
      field.focus()
      target.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      now += HOLD_AFTER_MS + 1

      s.keyboard(true)

      expect(s.at()).toBe(brought ? g.top + g.height - 20 : 590)
      cleanup()
    }
    field.remove()
  })

  it('leaves a late keyboard alone when the reader scrolled by wheel while the place was still held', () => {
    g.height += KEYBOARD
    const s = setup()
    s.scrollTo(360)
    s.select()
    s.unselect()
    s.el.dispatchEvent(new Event('wheel', { bubbles: true }))
    s.scrollTo(300)
    now += HOLD_AFTER_MS + 1

    s.keyboard(true)

    expect(g.scrollTop).toBe(300)
  })

  it('says so when it held the place late, even where that needed no scroll; not within the time it holds', () => {
    g.height += KEYBOARD
    const s = setup()
    s.scrollTo(360)
    g.text = 380 // high on the screen: in view with the keyboard up too
    s.select()
    s.unselect()
    now += HOLD_AFTER_MS + 1
    s.keyboard(true)
    expect(g.scrollTop).toBe(360)
    expect(late).toHaveBeenCalled()

    late.mockClear()
    s.keyboard(false)
    s.select()
    s.unselect()
    s.keyboard(true)
    expect(late).not.toHaveBeenCalled()
  })

  it('still knows the place when the view went back to its end by itself; not when the reader took it there', () => {
    g.height += KEYBOARD
    g.text = 500
    const s = setup()
    const late = (scroll: () => void) => {
      s.scrollTo(300)
      s.select()
      s.unselect()
      now += HOLD_AFTER_MS + 1
      scroll()
      s.keyboard(true)
      const at = g.scrollTop
      s.keyboard(false)
      return at
    }
    expect(late(() => s.scrollTo(360))).toBe(300) // the end: followed
    expect(
      late(() => {
        s.el.dispatchEvent(new Event('wheel', { bubbles: true }))
        s.scrollTo(360)
      }),
    ).toBe(360)
  })

  it('takes the box alone getting smaller late (a draft of more lines) for no keyboard', () => {
    const s = setup()
    s.scrollTo(700) // the end
    s.select()
    s.unselect()
    now += HOLD_AFTER_MS + 1

    g.height -= 40
    act(() => {
      for (const cb of observers) cb()
    })

    expect(g.scrollTop).toBe(700)
    expect(late).not.toHaveBeenCalled()
  })

  it('forgets the place once the box has grown again', () => {
    g.height += KEYBOARD
    const s = setup()
    s.scrollTo(300)
    s.select()
    s.unselect()
    now += HOLD_AFTER_MS + 1
    g.height -= KEYBOARD // no keyboard: a smaller box, which then grows, and shrinks again
    g.height += KEYBOARD + 10
    act(() => observers.forEach((cb) => cb()))

    s.keyboard(true)

    expect(g.scrollTop).toBe(300)
  })

  it('leaves a resize alone when nothing is selected', () => {
    const s = setup()
    s.scrollTo(700)

    s.keyboard(false)

    expect(g.scrollTop).toBe(360) // the browser's own clamp
    expect(s.slack()).toBe(0)
  })

  it('stops holding a let-go selection after a moment', () => {
    const s = setup()
    s.scrollTo(700)
    s.select()
    s.unselect()

    now += HOLD_AFTER_MS + 1
    s.keyboard(false)

    expect(g.scrollTop).toBe(360)
  })

  it('drops the slack as the reader scrolls it away, never moving what shows', () => {
    const s = setup()
    s.scrollTo(700)
    s.select()
    s.keyboard(false)
    s.unselect()
    now += HOLD_AFTER_MS + 1

    s.scrollTo(500) // up by 200: 140 px of the slack still shows
    expect(s.slack()).toBe(140)
    expect(g.scrollTop).toBe(500)
    s.scrollTo(300)
    expect(s.slack()).toBe(0)
    expect(g.scrollTop).toBe(300)
  })
})
