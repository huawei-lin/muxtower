import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ImageViewer } from './image-viewer'

afterEach(() => vi.unstubAllGlobals())

function gallery(index: number | null, go = vi.fn()) {
  return (
    <ImageViewer count={3} index={index} onIndexChange={go} onClose={vi.fn()} title={() => 'Gallery'} slide={() => <img alt="Photo" />} />
  )
}

function setup() {
  const go = vi.fn()
  const { rerender } = render(gallery(1, go))
  const stage = screen.getByTestId('image-stage')
  const inner = stage.firstElementChild as HTMLElement
  const image = screen.getByAltText('Photo')
  const frame = vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 400, 400))
  const box = vi.spyOn(image, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 400, 400))
  Object.defineProperties(image, { naturalWidth: { value: 800 }, naturalHeight: { value: 400 } })
  // Chromium delivers pointer events first, then touch events with only moved fingers in changedTouches.
  const contacts = new Map<
    number,
    { target: HTMLElement; identifier: number; clientX: number; clientY: number; screenX: number; screenY: number }
  >()
  function finger(action: 'down' | 'move' | 'up' | 'cancel', id: number, x: number, y = 200) {
    const touch = { target: stage, identifier: id, clientX: x, clientY: y, screenX: x, screenY: y }
    if (action === 'down' || action === 'move') contacts.set(id, touch)
    else contacts.delete(id)
    const pointer = { down: fireEvent.pointerDown, move: fireEvent.pointerMove, up: fireEvent.pointerUp, cancel: fireEvent.pointerCancel }
    pointer[action](stage, { pointerId: id, pointerType: 'touch', clientX: x, clientY: y })
    const event = { down: fireEvent.touchStart, move: fireEvent.touchMove, up: fireEvent.touchEnd, cancel: fireEvent.touchCancel }
    event[action](stage, { targetTouches: [...contacts.values()], touches: [...contacts.values()], changedTouches: [touch] })
  }
  return { stage, inner, frame, box, finger, rerender, go }
}

it('zooms about the midpoint, hands off to one finger and never swipes on pinch release', () => {
  const { finger, inner, frame, box, go } = setup()
  finger('down', 1, 150)
  finger('down', 2, 250)
  finger('move', 1, 50)
  finger('move', 2, 350)
  expect(inner.style.transform).toBe('translate3d(0px, 0px, 0) scale(3)')
  finger('up', 2, 350)
  finger('move', 1, 100, 230)
  expect(inner.style.transform).toBe('translate3d(50px, 30px, 0) scale(3)')
  finger('move', 1, 800, 800)
  expect(inner.style.transform).toBe('translate3d(400px, 100px, 0) scale(3)')
  finger('up', 1, 800, 800)
  expect(frame).toHaveBeenCalledTimes(1)
  expect(box).toHaveBeenCalledTimes(1)
  box.mockReturnValue(new DOMRect(0, 0, 1200, 1200))
  finger('down', 3, 50)
  finger('down', 4, 350)
  finger('move', 3, 170)
  finger('move', 4, 230)
  finger('up', 4, 230)
  finger('move', 3, 10)
  finger('up', 3, 10)
  expect(inner.style.transform).toBe('')
  expect(go).not.toHaveBeenCalled()
  finger('down', 5, 300)
  finger('move', 5, 150)
  finger('up', 5, 150)
  expect(go).toHaveBeenCalledExactlyOnceWith(2)
})

it.each([1, 2])('keeps a stationary finger anchored and continues after lifting finger %i', (id) => {
  const { finger, inner } = setup()
  finger('down', 1, 150)
  finger('down', 2, 250)
  finger('move', id, id === 1 ? 50 : 350)
  const x = id === 1 ? -50 : 50
  expect(inner.style.transform).toBe(`translate3d(${x}px, 0px, 0) scale(2)`)
  finger('up', id, id === 1 ? 50 : 350)
  finger('move', 3 - id, id === 1 ? 275 : 175)
  expect(inner.style.transform).toBe(`translate3d(${x + 25}px, 0px, 0) scale(2)`)
})

it.each(['third', 'cancel', 'lost'] as const)('clears zoom, captures and stale moves on %s', (reason) => {
  const { finger, stage, inner } = setup()
  stage.hasPointerCapture = () => true
  stage.releasePointerCapture = vi.fn()
  finger('down', 1, 150)
  finger('down', 2, 250)
  finger('move', 1, 50)
  expect(inner.style.transform).toContain('scale(2)')
  if (reason === 'third') finger('down', 3, 320)
  else if (reason === 'cancel') finger('cancel', 1, 50)
  else fireEvent.lostPointerCapture(stage, { pointerId: 1 })
  finger('move', 2, 251)
  expect(stage.releasePointerCapture).toHaveBeenCalledWith(2)
  expect(inner.style.transform).toBe('')
})

it('clamps to painted bounds on resize and refreshes wheel geometry even at 1x', () => {
  const callbacks: (() => void)[] = []
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        callbacks.push(callback)
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  const { stage, inner, box, frame } = setup()
  const wheel = (clientX: number, deltaY: number) => fireEvent.wheel(stage, { ctrlKey: true, clientX, clientY: 200, deltaY })
  wheel(0, -500)
  expect(inner.style.transform).toBe('translate3d(800px, 0px, 0) scale(5)')
  frame.mockReturnValue(new DOMRect(0, 0, 800, 400))
  box.mockReturnValue(new DOMRect(0, 0, 2000, 2000))
  callbacks.forEach((f) => f())
  expect(inner.style.transform).toBe('translate3d(600px, 0px, 0) scale(5)')
  wheel(400, 500)
  expect(inner.style.transform).toBe('')
  frame.mockReturnValue(new DOMRect(0, 0, 600, 400))
  box.mockReturnValue(new DOMRect(0, 0, 600, 400))
  callbacks.forEach((f) => f())
  wheel(300, -500)
  expect(inner.style.transform).toBe('translate3d(0px, 0px, 0) scale(5)')
})

it('forgets taps and detaches zoom on switch and close', () => {
  const { stage, rerender } = setup()
  const tap = () => {
    const node = screen.getByTestId('image-stage')
    fireEvent.pointerDown(node, { pointerId: 1, clientX: 50 })
    fireEvent.pointerUp(node, { pointerId: 1, clientX: 50 })
    return (node.firstElementChild as HTMLElement).style.transform
  }
  tap()
  rerender(gallery(2))
  expect(tap()).toBe('')
  expect(fireEvent(stage, new Event('gesturestart', { cancelable: true }))).toBe(true)
  expect(tap()).toContain('scale(2)')
  tap()
  rerender(gallery(null))
  rerender(gallery(2))
  expect(tap()).toBe('')
})

it.each([1, 2])('can replace finger %i, cancel repeatedly and start a new pinch', (id) => {
  const { finger, inner, go } = setup()
  for (let n = 0; n < 3; n++) {
    finger('down', 1, 150)
    finger('down', 2, 250)
    finger('move', 2, 350)
    expect(inner.style.transform).toContain('scale(2)')
    finger('up', id, id === 1 ? 150 : 350)
    finger('down', 3, 250)
    finger('move', 3, id === 1 ? 150 : 350)
    expect(inner.style.transform).toContain('scale(4)')
    finger('cancel', 3, 250)
    finger('up', 3 - id, 50)
    expect(inner.style.transform).toBe('')
  }
  expect(go).not.toHaveBeenCalled()
})

it.each([true, false])('leaves a split gesture alone (header first: %s)', (first) => {
  const { stage, go, inner } = setup()
  const header = screen.getByRole('heading', { name: 'Gallery' })
  const inside = { identifier: 1, target: stage, clientX: 150, clientY: 200, screenX: 150, screenY: 200 }
  const outside = { ...inside, identifier: 2, target: header }
  if (first) fireEvent.touchStart(header, { touches: [outside], changedTouches: [outside] })
  fireEvent.pointerDown(stage, { pointerId: 1, clientX: 150 })
  fireEvent.touchStart(stage, { touches: first ? [inside, outside] : [inside], changedTouches: [inside] })
  if (!first) fireEvent.touchStart(header, { touches: [inside, outside], changedTouches: [outside] })
  fireEvent.pointerMove(stage, { pointerId: 1, clientX: 50 })
  fireEvent.pointerUp(stage, { pointerId: 1, clientX: 50 })
  expect(go).not.toHaveBeenCalled()
  expect(inner.style.transform).toBe('')
})

it.each(['third', 'cancel'])('ignores replacement fingers after %s until everyone lifts', (reason) => {
  const { finger, inner, go } = setup()
  finger('down', 1, 150)
  finger('down', 2, 250)
  finger('move', 1, 50)
  expect(inner.style.transform).toContain('scale(2)')
  if (reason === 'third') {
    finger('down', 3, 300)
    finger('up', 3, 300)
    finger('up', 1, 50)
  } else finger('cancel', 1, 50)
  finger('down', 4, 150)
  finger('move', 4, 10)
  finger('up', 4, 10)
  finger('up', 2, 250)
  expect(inner.style.transform).toBe('')
  expect(go).not.toHaveBeenCalled()
  finger('down', 5, 150)
  finger('down', 6, 250)
  finger('move', 6, 350)
  expect(inner.style.transform).toContain('scale(2)')
})

it('keeps the remaining pan active when an unrelated dialog touch is cancelled', () => {
  const { finger, inner, stage } = setup()
  finger('down', 1, 150)
  finger('down', 2, 250)
  finger('move', 1, 50)
  finger('up', 1, 50)
  fireEvent.touchCancel(screen.getByRole('heading'), { touches: [{ target: stage, identifier: 2 }] })
  finger('move', 2, 280)
  expect(inner.style.transform).toBe('translate3d(-20px, 0px, 0) scale(2)')
})

it('zooms smoothly around the cursor with mouse wheel (pixel and line delta modes), pans cleanly, and snaps back at 1x', () => {
  const { stage, inner } = setup()
  const scaleOf = () => Number(/scale\(([^)]+)\)/.exec(inner.style.transform)?.[1] ?? '1')

  // Mouse wheel up at top-left quadrant zooms in gently (~1.28x per 100px notch) and anchors toward cursor
  fireEvent.wheel(stage, { clientX: 100, clientY: 200, deltaY: -100, deltaMode: 0 })
  const firstScale = scaleOf()
  expect(firstScale).toBeCloseTo(Math.exp(0.25), 4)
  expect(inner.style.transform).toContain('translate3d(')

  // Firefox line-mode wheel up zooms further consistently
  fireEvent.wheel(stage, { clientX: 100, clientY: 200, deltaY: -3, deltaMode: 1 })
  expect(scaleOf()).toBeCloseTo(Math.exp(0.49), 4)

  // Mouse drag pans cleanly after wheel zoom
  fireEvent.pointerDown(stage, { pointerId: 1, pointerType: 'mouse', button: 0, clientX: 200, clientY: 200 })
  fireEvent.pointerMove(stage, { pointerId: 1, pointerType: 'mouse', clientX: 180, clientY: 200 })
  fireEvent.pointerUp(stage, { pointerId: 1, pointerType: 'mouse', clientX: 180, clientY: 200 })
  expect(scaleOf()).toBeCloseTo(Math.exp(0.49), 4)

  // Large wheel up clamps to 5x, and scrolling down resets cleanly to 1x
  fireEvent.wheel(stage, { clientX: 200, clientY: 200, deltaY: -2000, deltaMode: 0 })
  expect(scaleOf()).toBe(5)
  fireEvent.wheel(stage, { clientX: 200, clientY: 200, deltaY: 2000, deltaMode: 0 })
  expect(inner.style.transform).toBe('')
})
