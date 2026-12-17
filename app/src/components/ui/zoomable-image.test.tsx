import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ZoomableImage } from './zoomable-image'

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

it('zooms on trackpad pinch (ctrl+wheel) and prevents native Safari gesture zoom', () => {
  render(<ZoomableImage src="blob:shot" alt="shot.png" />)
  const stage = screen.getByTestId('zoom-stage')

  const wheel = new WheelEvent('wheel', { deltaY: -70, ctrlKey: true, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheel)
  expect(wheel.defaultPrevented).toBe(true)
  expect(Number(screen.getByTestId('zoom-level').textContent?.replace('%', ''))).toBeGreaterThan(100)

  const gesture = new Event('gesturestart', { cancelable: true })
  fireEvent(stage, gesture)
  expect(gesture.defaultPrevented).toBe(true)
})
