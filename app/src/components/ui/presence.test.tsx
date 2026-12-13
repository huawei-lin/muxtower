import { act, render } from '@testing-library/react'
import { useCallback, useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { ToolbarChip, ToolbarSlot } from './composer-toolbar'
import { CrossFadeText } from './cross-fade-text'
import { PRESENCE_MS } from './presence'
import { fontsLoading } from '@/test/fonts'

const motion = (reduced: boolean) =>
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: reduced && q.includes('reduced-motion'),
    addEventListener() {},
    removeEventListener() {},
  }))
afterEach(() => vi.unstubAllGlobals())

const chip = () => document.querySelector<HTMLElement>('[data-toolbar-control]')!

it('a chip comes in from nothing (faded, 0.96) and goes back to it; its width is its content’s', () => {
  motion(false)
  const { rerender } = render(<ToolbarChip>Live</ToolbarChip>)
  expect(chip().style.opacity).toBe('1')
  expect(chip().style.scale).toBe('1')
  expect(chip().style.width).toMatch(/px$/) // measured, not a fixed max-width
  rerender(<ToolbarChip present={false}>Live</ToolbarChip>)
  expect(chip().style.opacity).toBe('0')
  expect(chip().style.scale).toBe('0.96')
  expect(chip().style.width).toBe('0px')
  expect(chip().hasAttribute('inert')).toBe(true)
})

it('reduced motion: it still fades, but does not scale', () => {
  motion(true)
  const { rerender } = render(<ToolbarChip>Live</ToolbarChip>)
  rerender(<ToolbarChip present={false}>Live</ToolbarChip>)
  expect(chip().style.opacity).toBe('0')
  expect(chip().style.scale).toBe('1')
})

it('words cross-fade: the old ones fade out over the new from where they were, then go', () => {
  vi.useFakeTimers()
  const played: { from: unknown; to: unknown }[] = []
  Element.prototype.animate = function (frames: Keyframe[]) {
    played.push({ from: frames[0].opacity, to: frames[1].opacity })
    return { cancel() {} } as Animation
  }
  Element.prototype.getAnimations = () => []
  const { rerender, container } = render(<CrossFadeText text="Live" />)
  rerender(<CrossFadeText text="✓ sent" />)
  expect(container.textContent).toBe('✓ sentLive') // the new in the flow, the old over it
  expect(container.querySelector('[aria-hidden]')!.textContent).toBe('Live')
  expect(played).toEqual([
    { from: 0, to: 1 }, // the new fades in
    { from: 1, to: 0 }, // the old fades out from the opacity it had
  ])
  act(() => void vi.advanceTimersByTime(PRESENCE_MS + 10))
  expect(container.textContent).toBe('✓ sent')
  delete (Element.prototype as Partial<Element>).animate
  delete (Element.prototype as Partial<Element>).getAnimations
  vi.useRealTimers()
})

it('a slot mounted without its control never shows it coming in; it comes and goes when asked', () => {
  vi.useFakeTimers()
  motion(false)
  const slot = () => document.querySelector<HTMLElement>('[data-testid="slot"]')!.parentElement!.parentElement!
  const { rerender } = render(
    <ToolbarSlot present={false}>
      <span data-testid="slot">L</span>
    </ToolbarSlot>,
  )
  expect(slot().style.display).toBe('none') // no gap in its row
  expect(slot().hasAttribute('data-gone')).toBe(true) // and marked so, for the toolbar's spacing
  expect(slot().getAttribute('aria-hidden')).toBe('true')
  rerender(
    <ToolbarSlot present>
      <span data-testid="slot">L</span>
    </ToolbarSlot>,
  )
  expect(slot().style.display).toBe('')
  expect(slot().hasAttribute('data-gone')).toBe(false)
  expect(slot().style.opacity).toBe('1')
  rerender(
    <ToolbarSlot present={false}>
      <span data-testid="slot">L</span>
    </ToolbarSlot>,
  )
  expect(slot().style.display).toBe('') // fading out
  expect(slot().hasAttribute('data-gone')).toBe(false)
  expect(slot().style.opacity).toBe('0')
  act(() => void vi.advanceTimersByTime(PRESENCE_MS + 10))
  expect(slot().style.display).toBe('none')
  expect(slot().hasAttribute('data-gone')).toBe(true)
  vi.useRealTimers()
})

it('the short words show, without an ellipsis, only where the whole text does not fit; none where they do not either (measured)', () => {
  motion(false)
  let room = 200
  const restore = widthsOf(() => room) // each text's own width: 120 whole, 70 short
  try {
    const words = () => document.querySelector('[data-words]')!.textContent
    const first = render(<CrossFadeText text="Commands only" short="Commands" />)
    expect(words()).toBe('Commands only') // room for it: the whole text
    first.unmount()
    room = 90
    const second = render(<CrossFadeText text="Commands only" short="Commands" />)
    expect(words()).toBe('Commands') // no room: the short words, not "Comm…"
    second.unmount()
    room = 50
    render(<CrossFadeText text="Commands only" short="Commands" />)
    expect(words()).toBe('') // not even for those: none, rather than "Co…"
  } finally {
    restore()
  }
})

/** Each text's own width (by its sizer: `text`, by default 120 whole and 70 short), and `room` for every other
 *  box measured. jsdom lays nothing out (no computed width): a layout width is the box's offsetWidth. */
function widthsOf(room: (this: HTMLElement) => number, text: (which: string) => number = (w) => ({ whole: 120, short: 70 })[w] ?? 0) {
  const offset = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')!
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
    configurable: true,
    get(this: HTMLElement) {
      const which = this.getAttribute('data-sizer')
      return which ? text(which) : room.call(this)
    },
  })
  return () => Object.defineProperty(HTMLElement.prototype, 'offsetWidth', offset)
}

/** `CrossFadeText` measuring its room in the box around it, as a callback ref hands it over. */
function InBox({ watch }: { watch?: (box: HTMLDivElement) => void }) {
  const [box, setBox] = useState<HTMLDivElement | null>(null)
  const place = useCallback(
    (node: HTMLDivElement | null) => {
      if (node) watch?.(node)
      setBox(node)
    },
    [watch],
  )
  return (
    <div>
      <div ref={place}>
        <CrossFadeText text="Commands only" short="Commands" within={box} />
      </div>
    </div>
  )
}
const words = () => document.querySelector('[data-words]')!.textContent

it('its room is measured in the box it is given, with what that box’s row leaves free (not a toolbar’s markup)', () => {
  motion(false)
  const restore = widthsOf(() => 50) // every box 50 wide: its own and its row
  try {
    const alone = render(<CrossFadeText text="Commands only" short="Commands" />)
    expect(words()).toBe('') // 50: not even the short words
    alone.unmount()
    render(<InBox />)
    expect(words()).toBe('Commands') // 50 of its own and 50 its row leaves free: the short words fit
  } finally {
    restore()
  }
})

it('its words fit by unrounded widths, with no slack: a part of a pixel short of the whole text, the short words', () => {
  motion(false)
  let whole = 100.3 // its room is 100: its own 50 and 50 its row leaves free
  const restore = widthsOf(
    () => 50,
    (which) => (which === 'whole' ? whole : 70),
  )
  try {
    const short = render(<InBox />)
    expect(words()).toBe('Commands') // 0.3 px too wide: "Commands on…" otherwise
    short.unmount()
    whole = 100
    render(<InBox />)
    expect(words()).toBe('Commands only') // exactly its room: whole
  } finally {
    restore()
  }
})

it('it waits out the box’s width transition, ended or cancelled, and lets go of both listeners', () => {
  motion(false)
  let easing = true
  const restore = widthsOf(() => 50)
  let box: HTMLDivElement | null = null
  const watch = (node: HTMLDivElement) => {
    box = node
    node.getAnimations = () => (easing ? [{ transitionProperty: 'width', playState: 'running' } as unknown as Animation] : [])
    vi.spyOn(node, 'addEventListener')
    vi.spyOn(node, 'removeEventListener')
  }
  try {
    const { unmount } = render(<InBox watch={watch} />)
    const target = box!
    const events = (fn: unknown) =>
      (fn as { mock: { calls: [string][] } }).mock.calls.map((c) => c[0]).filter((e) => e.startsWith('transition'))
    expect(events(target.addEventListener).sort()).toEqual(['transitioncancel', 'transitionend'])
    expect(words()).toBe('Commands only') // not measured yet: as it was
    // Another of its transitions ending is not the one waited for.
    act(() => void target.dispatchEvent(Object.assign(new Event('transitionend'), { propertyName: 'opacity' })))
    expect(words()).toBe('Commands only')
    // Its width cancelled by a new one, which has settled: measured, and both listeners taken off.
    easing = false
    act(() => void target.dispatchEvent(Object.assign(new Event('transitioncancel'), { propertyName: 'width' })))
    expect(words()).toBe('Commands')
    expect(events(target.removeEventListener).sort()).toEqual(['transitioncancel', 'transitionend'])
    // Unmounted while waiting: both taken off too.
    easing = true
    unmount()
    const again = render(<InBox watch={watch} />)
    const next = box!
    again.unmount()
    expect(events(next.removeEventListener).sort()).toEqual(['transitioncancel', 'transitionend'])
  } finally {
    restore()
  }
})

it('a chip follows what it holds without redoing its presence on every render', async () => {
  motion(false)
  let observers = 0
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor() {
        observers++
      }
      observe() {}
      disconnect() {}
    },
  )
  const offset = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')!
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
    configurable: true,
    get(this: HTMLElement) {
      return (this.textContent ?? '').length * 10
    },
  })
  try {
    const { rerender } = render(<ToolbarChip>Live</ToolbarChip>)
    expect(chip().style.width).toBe('40px')
    const after = observers
    rerender(<ToolbarChip>Live</ToolbarChip>) // a render that changes nothing it holds
    expect(observers).toBe(after)
    rerender(<ToolbarChip>✓ sent</ToolbarChip>) // what it holds changing: followed, from its content
    await act(async () => {})
    expect(chip().style.width).toBe('60px')
    expect(observers).toBe(after)
    rerender(<ToolbarChip present={false}>✓ sent</ToolbarChip>) // its presence changing: done again
    expect(chip().style.width).toBe('0px')
  } finally {
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', offset)
  }
})

it('a chip is as wide as its unrounded content, rounded up: never a part of a pixel short ("Li…")', () => {
  motion(false)
  const real = window.getComputedStyle
  // Its content's laid-out width a fraction past a whole pixel (offsetWidth would round it down to 149).
  vi.spyOn(window, 'getComputedStyle').mockImplementation((el, pseudo) => {
    const style = real(el, pseudo)
    if (!(el as Element).parentElement?.hasAttribute('data-toolbar-control')) return style
    return new Proxy(style, {
      get: (target, prop) => (prop === 'width' ? '149.08px' : (Reflect.get(target, prop) as unknown)),
    })
  })
  try {
    render(<ToolbarChip>Live</ToolbarChip>)
    expect(chip().style.width).toBe('150px')
  } finally {
    vi.restoreAllMocks()
  }
})

it('a chip measured in the fallback font is measured again once the web font has loaded', async () => {
  motion(false)
  let perLetter = 10 // the fallback: narrower than the web font
  const offset = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')!
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
    configurable: true,
    get(this: HTMLElement) {
      return (this.textContent ?? '').length * perLetter
    },
  })
  const fonts = fontsLoading('loading')
  try {
    const { unmount } = render(<ToolbarChip>Live</ToolbarChip>)
    expect(chip().style.width).toBe('40px')
    perLetter = 11 // the web font in: no words or controls changed, only their width
    fonts.loaded()
    expect(chip().style.width).toBe('44px') // not "Li…" in a box still the fallback's width
    await act(async () => {}) // `ready` resolving: measured again, the same
    expect(chip().style.width).toBe('44px')
    const kept = chip()
    unmount()
    perLetter = 12
    fonts.loaded() // gone: no longer listened to
    expect(kept.style.width).toBe('44px')
  } finally {
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', offset)
    fonts.restore()
  }
})

it('its words decide again once the web font has loaded: the whole text where it now fits', () => {
  motion(false)
  let whole = 120 // the fallback: wider than the web font
  const restore = widthsOf(
    () => 50, // its own box and its row's slack: 100 in all
    (which) => (which === 'whole' ? whole : 70),
  )
  const fonts = fontsLoading('loaded')
  try {
    render(<InBox />)
    expect(words()).toBe('Commands')
    whole = 95
    fonts.loaded()
    expect(words()).toBe('Commands only')
  } finally {
    restore()
    fonts.restore()
  }
})

it('its row is summed by layout widths: a sibling scaling in (0.96, here 0.5) leaves no more room than it will', () => {
  motion(false)
  const restore = widthsOf(function (this: Element) {
    return this.hasAttribute('data-row') ? 200 : 50 // the row 200 wide; its own box 50
  })
  try {
    // Shown (jsdom draws nothing), and drawn at `drawn` px wide.
    const shown = (n: HTMLElement, drawn: number) => {
      n.getClientRects = () => [{}] as unknown as DOMRectList
      n.getBoundingClientRect = () => ({ width: drawn }) as DOMRect
    }
    function Row() {
      const [box, setBox] = useState<HTMLDivElement | null>(null)
      return (
        <div data-row="">
          <div style={{ width: '100px' }} ref={(n) => void (n && shown(n, 50))} />
          <div style={{ width: '50px' }} ref={(n) => void (n && shown(n, 50), setBox(n))}>
            <CrossFadeText text="Commands only" short="Commands" within={box} />
          </div>
        </div>
      )
    }
    render(<Row />)
    // 200 − 100 − 50 = 50 free, and its own 50: 100, short of the whole 120. Scaled, it would have seemed 150.
    expect(words()).toBe('Commands')
  } finally {
    restore()
  }
})
