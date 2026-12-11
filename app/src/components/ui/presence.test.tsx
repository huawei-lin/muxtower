import { act, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ToolbarChip, ToolbarSlot } from './composer-toolbar'
import { CrossFadeText } from './cross-fade-text'
import { PRESENCE_MS } from './presence'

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
  expect(slot().getAttribute('aria-hidden')).toBe('true')
  rerender(
    <ToolbarSlot present>
      <span data-testid="slot">L</span>
    </ToolbarSlot>,
  )
  expect(slot().style.display).toBe('')
  expect(slot().style.opacity).toBe('1')
  rerender(
    <ToolbarSlot present={false}>
      <span data-testid="slot">L</span>
    </ToolbarSlot>,
  )
  expect(slot().style.display).toBe('') // fading out
  expect(slot().style.opacity).toBe('0')
  act(() => void vi.advanceTimersByTime(PRESENCE_MS + 10))
  expect(slot().style.display).toBe('none')
  vi.useRealTimers()
})

it('the short words show, without an ellipsis, only where the whole text does not fit; none where they do not either (measured)', () => {
  motion(false)
  let room = 200
  const widths: Record<string, number> = { whole: 120, short: 70 } // each text's own width
  const scroll = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollWidth')!
  const client = Object.getOwnPropertyDescriptor(Element.prototype, 'clientWidth')!
  Object.defineProperty(Element.prototype, 'scrollWidth', {
    configurable: true,
    get(this: Element) {
      return widths[this.getAttribute('data-sizer') ?? ''] ?? 0
    },
  })
  Object.defineProperty(Element.prototype, 'clientWidth', { configurable: true, get: () => room })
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
    Object.defineProperty(Element.prototype, 'scrollWidth', scroll)
    Object.defineProperty(Element.prototype, 'clientWidth', client)
  }
})
