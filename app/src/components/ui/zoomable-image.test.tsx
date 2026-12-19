import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ZoomableImage } from './zoomable-image'

function touch(stage: HTMLElement, id: number, x: number, y = 200) {
  return { identifier: id, clientX: x, clientY: y, target: stage }
}

it('supports two-finger pinch-to-zoom, single-finger pan after pinch, and resets cleanly below 1x', () => {
  render(<ZoomableImage src="blob:shot" alt="shot.png" />)
  const stage = screen.getByTestId('zoom-stage')
  const img = screen.getByRole('img', { name: 'shot.png' })

  vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({
    top: 0,
    left: 0,
    right: 400,
    bottom: 400,
    width: 400,
    height: 400,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  })
  Object.defineProperty(stage, 'clientWidth', { value: 400, configurable: true })
  Object.defineProperty(stage, 'clientHeight', { value: 400, configurable: true })
  Object.defineProperty(img, 'offsetWidth', { value: 400, configurable: true })
  Object.defineProperty(img, 'offsetHeight', { value: 200, configurable: true })

  fireEvent.pointerDown(stage, { clientX: 150, clientY: 200, pointerId: 1, pointerType: 'touch' })
  fireEvent.pointerDown(stage, { clientX: 250, clientY: 200, pointerId: 2, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 75, clientY: 200, pointerId: 1, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 325, clientY: 200, pointerId: 2, pointerType: 'touch' })
  expect(screen.getByTestId('zoom-level').textContent).toBe('250%')

  // Lift one finger and drag with the other
  fireEvent.pointerUp(stage, { clientX: 325, clientY: 200, pointerId: 2, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 125, clientY: 220, pointerId: 1, pointerType: 'touch' })
  expect(img.style.transform).toBe('translate3d(50px, 20px, 0) scale(2.5)')
  fireEvent.pointerUp(stage, { clientX: 125, clientY: 220, pointerId: 1, pointerType: 'touch' })

  // Pinch back down to 100%
  fireEvent.pointerDown(stage, { clientX: 50, clientY: 200, pointerId: 3, pointerType: 'touch' })
  fireEvent.pointerDown(stage, { clientX: 350, clientY: 200, pointerId: 4, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 180, clientY: 200, pointerId: 3, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 220, clientY: 200, pointerId: 4, pointerType: 'touch' })
  fireEvent.pointerUp(stage, { clientX: 220, clientY: 200, pointerId: 4, pointerType: 'touch' })
  fireEvent.pointerUp(stage, { clientX: 180, clientY: 200, pointerId: 3, pointerType: 'touch' })
  expect(screen.getByTestId('zoom-level').textContent).toBe('100%')
  expect(img.style.transform).toBe('translate3d(0px, 0px, 0) scale(1)')
})

it('toggles 200% zoom on touch double-tap without double-toggling on a trailing synthetic dblclick', () => {
  render(<ZoomableImage src="blob:shot" alt="shot.png" />)
  const stage = screen.getByTestId('zoom-stage')
  const tap = () => {
    fireEvent.pointerDown(stage, { clientX: 100, clientY: 100, pointerId: 1, pointerType: 'touch' })
    fireEvent.pointerUp(stage, { clientX: 100, clientY: 100, pointerId: 1, pointerType: 'touch' })
  }
  tap()
  tap()
  expect(screen.getByTestId('zoom-level').textContent).toBe('200%')
  // Trailing synthetic dblclick fired by some mobile browsers must not immediately undo zoom
  fireEvent.doubleClick(stage, { clientX: 100, clientY: 100 })
  expect(screen.getByTestId('zoom-level').textContent).toBe('200%')
  tap()
  tap()
  expect(screen.getByTestId('zoom-level').textContent).toBe('100%')
})

it('zooms on mouse wheel (pixel and line delta modes) and trackpad pinch (ctrl+wheel), ignoring horizontal scroll', () => {
  render(<ZoomableImage src="blob:shot" alt="shot.png" />)
  const stage = screen.getByTestId('zoom-stage')

  const horiz = new WheelEvent('wheel', { deltaX: 80, deltaY: -10, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, horiz)
  expect(horiz.defaultPrevented).toBe(false)
  expect(screen.getByTestId('zoom-level').textContent).toBe('100%')

  const wheelIn = new WheelEvent('wheel', { deltaY: -100, deltaMode: 0, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheelIn)
  expect(wheelIn.defaultPrevented).toBe(true)
  expect(screen.getByTestId('zoom-level').textContent).toBe(`${Math.round(Math.exp(0.25) * 100)}%`)

  const lineIn = new WheelEvent('wheel', { deltaY: -3, deltaMode: 1, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, lineIn)
  expect(lineIn.defaultPrevented).toBe(true)
  expect(screen.getByTestId('zoom-level').textContent).toBe(`${Math.round(Math.exp(0.49) * 100)}%`)

  const wheelOut = new WheelEvent('wheel', { deltaY: 500, deltaMode: 0, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheelOut)
  expect(wheelOut.defaultPrevented).toBe(true)
  expect(screen.getByTestId('zoom-level').textContent).toBe('100%')

  const pinch = new WheelEvent('wheel', { deltaY: -70, ctrlKey: true, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, pinch)
  expect(pinch.defaultPrevented).toBe(true)
  expect(Number(screen.getByTestId('zoom-level').textContent?.replace('%', ''))).toBeGreaterThan(100)

  const gesture = new Event('gesturestart', { cancelable: true })
  fireEvent(stage, gesture)
  expect(gesture.defaultPrevented).toBe(true)
})

it('scales strictly up on two-finger spread and down on pinch together even after a lost pointer', () => {
  render(<ZoomableImage src="blob:shot" alt="shot.png" />)
  const stage = screen.getByTestId('zoom-stage')

  // Simulate an interrupted earlier touch leaving no ghost pointer
  fireEvent.pointerDown(stage, { clientX: 50, clientY: 200, pointerId: 9, pointerType: 'touch' })
  fireEvent.lostPointerCapture(stage, { pointerId: 9, pointerType: 'touch' })

  const t1Start = touch(stage, 1, 150)
  const t2Start = touch(stage, 2, 250)
  fireEvent.touchStart(stage, { touches: [t1Start], changedTouches: [t1Start], targetTouches: [t1Start] })
  fireEvent.touchStart(stage, { touches: [t1Start, t2Start], changedTouches: [t2Start], targetTouches: [t1Start, t2Start] })

  // Spread fingers apart (100px -> 300px) => zoom IN to 300%
  const t1Wide = touch(stage, 1, 50)
  const t2Wide = touch(stage, 2, 350)
  fireEvent.touchMove(stage, { touches: [t1Wide, t2Wide], changedTouches: [t1Wide, t2Wide], targetTouches: [t1Wide, t2Wide] })
  expect(screen.getByTestId('zoom-level').textContent).toBe('300%')

  // Pinch fingers together (300px -> 150px) => zoom OUT to 150%
  const t1Narrow = touch(stage, 1, 125)
  const t2Narrow = touch(stage, 2, 275)
  fireEvent.touchMove(stage, { touches: [t1Narrow, t2Narrow], changedTouches: [t1Narrow, t2Narrow], targetTouches: [t1Narrow, t2Narrow] })
  expect(screen.getByTestId('zoom-level').textContent).toBe('150%')

  fireEvent.touchEnd(stage, { touches: [], changedTouches: [t1Narrow, t2Narrow], targetTouches: [] })
})

it('opens a save menu on touch long-press and downloads on Save image', async () => {
  vi.useFakeTimers()
  class FakePointerEvent extends MouseEvent {
    pointerId: number
    pointerType: string
    constructor(type: string, init: PointerEventInit = {}) {
      super(type, init)
      this.pointerId = init.pointerId ?? 1
      this.pointerType = init.pointerType ?? 'mouse'
    }
  }
  vi.stubGlobal('PointerEvent', FakePointerEvent)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ blob: async () => new Blob(['png'], { type: 'image/png' }) }))
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  URL.createObjectURL = vi.fn(() => 'blob:dl')
  URL.revokeObjectURL = vi.fn()

  render(<ZoomableImage src="blob:shot" alt="shot.png" />)
  const stage = screen.getByTestId('zoom-stage')
  fireEvent(stage, new FakePointerEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100, pointerId: 1, pointerType: 'touch' }))
  await act(async () => {
    await vi.advanceTimersByTimeAsync(460)
  })
  fireEvent(stage, new FakePointerEvent('pointerup', { bubbles: true, clientX: 100, clientY: 100, pointerId: 1, pointerType: 'touch' }))
  expect(screen.getByRole('menu', { name: 'Image actions' })).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Save image' }))
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
  expect(click).toHaveBeenCalledTimes(1)

  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})
