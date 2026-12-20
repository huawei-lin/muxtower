import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'
import { ImageViewer } from './image-viewer'
import { VideoPlayer } from './video'

function touch(stage: HTMLElement, id: number, x: number, y = 200) {
  return { identifier: id, clientX: x, clientY: y, target: stage }
}

function Viewer({ onPage }: { onPage?: () => void }) {
  const [index, setIndex] = useState<number | null>(1)
  return (
    <div onPointerDown={onPage} onPointerUp={onPage}>
      <ImageViewer
        count={3}
        index={index}
        onIndexChange={setIndex}
        onClose={() => setIndex(null)}
        title={(i) => `Picture ${i + 1}`}
        slide={(i) => <img alt={`slide ${i + 1}`} />}
      />
    </div>
  )
}

it('steps with the arrow keys and says where it is, at either end staying put', () => {
  render(<Viewer />)
  expect(screen.getByText('2 / 3')).toBeInTheDocument()
  const dialog = screen.getByRole('dialog')
  fireEvent.keyDown(dialog, { key: 'ArrowRight' })
  expect(screen.getByAltText('slide 3')).toBeInTheDocument()
  fireEvent.keyDown(dialog, { key: 'ArrowRight' }) // the last: stays
  expect(screen.getByText('3 / 3')).toBeInTheDocument()
  fireEvent.keyDown(dialog, { key: 'ArrowLeft' })
  fireEvent.keyDown(dialog, { key: 'ArrowLeft' })
  expect(screen.getByText('1 / 3')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Next' }))
  expect(screen.getByText('2 / 3')).toBeInTheDocument()
})

it('goes on with a swipe, which never reaches the page under it, and closes on Esc', () => {
  const page = vi.fn()
  render(<Viewer onPage={page} />)
  const stage = screen.getByTestId('image-stage')
  fireEvent.pointerDown(stage, { clientX: 300, clientY: 100, pointerId: 1 })
  fireEvent.pointerMove(stage, { clientX: 150, clientY: 110, pointerId: 1 })
  fireEvent.pointerUp(stage, { clientX: 150, clientY: 110, pointerId: 1 })
  expect(screen.getByText('3 / 3')).toBeInTheDocument() // swiped left: the next
  expect(page).not.toHaveBeenCalled() // the Pager (views) never saw it
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('zooms in on a double tap, and out on another', () => {
  render(<Viewer />)
  const stage = screen.getByTestId('image-stage')
  const tap = () => {
    fireEvent.pointerDown(stage, { clientX: 100, clientY: 100, pointerId: 1 })
    fireEvent.pointerUp(stage, { clientX: 100, clientY: 100, pointerId: 1 })
  }
  tap()
  tap()
  expect((stage.firstElementChild as HTMLElement).style.transform).toContain('scale(2)')
  tap()
  tap()
  expect((stage.firstElementChild as HTMLElement).style.transform).toBe('')
})

function VideoViewer() {
  const [index, setIndex] = useState<number | null>(0)
  return (
    <ImageViewer
      count={2}
      index={index}
      onIndexChange={setIndex}
      onClose={() => setIndex(null)}
      title={(i) => `Item ${i + 1}`}
      slide={(i) => (i === 0 ? <VideoPlayer src="blob:clip" label="clip.webm" /> : <img alt="slide 2" />)}
    />
  )
}

/** The player as laid out: 400 px tall from the top of the page. */
function placeVideo() {
  const video = screen.getByLabelText('clip.webm', { selector: 'video' })
  video.getBoundingClientRect = () => ({
    top: 0,
    bottom: 400,
    left: 0,
    right: 600,
    width: 600,
    height: 400,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  })
  return video
}

it('pauses a video it moves away from, by swipe, key or arrow, and on close', () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  render(<VideoViewer />)
  const video = placeVideo()
  fireEvent.pointerDown(video, { clientX: 400, clientY: 100, pointerId: 1 })
  fireEvent.pointerMove(video, { clientX: 250, clientY: 105, pointerId: 1 })
  fireEvent.pointerUp(video, { clientX: 250, clientY: 105, pointerId: 1 })
  expect(screen.getByText('2 / 2')).toBeInTheDocument() // a swipe on the picture still turns
  expect(pause).toHaveBeenCalledTimes(1)
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'ArrowLeft' })
  expect(screen.getByText('1 / 2')).toBeInTheDocument()
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(pause).toHaveBeenCalledTimes(2) // leaving slide 2 (no video there) paused nothing; closing on the video did
  pause.mockRestore()
})

it('leaves taps and drags on its controls to the player: no capture, no zoom, no swipe', () => {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  render(<VideoViewer />)
  const video = placeVideo()
  const capture = vi.fn()
  screen.getByTestId('image-stage').setPointerCapture = capture
  for (let i = 0; i < 2; i++) {
    fireEvent.pointerDown(video, { clientX: 300, clientY: 200, pointerId: 1 })
    fireEvent.pointerUp(video, { clientX: 300, clientY: 200, pointerId: 1 })
  }
  expect(capture).not.toHaveBeenCalled() // a captured pointer's click would land on the stage, not the player
  expect((screen.getByTestId('image-stage').firstElementChild as HTMLElement).style.transform).toBe('') // no zoom
  fireEvent.pointerDown(video, { clientX: 400, clientY: 380, pointerId: 1 }) // on the controls: scrubbing
  fireEvent.pointerMove(video, { clientX: 100, clientY: 380, pointerId: 1 })
  fireEvent.pointerUp(video, { clientX: 100, clientY: 380, pointerId: 1 })
  expect(screen.getByText('1 / 2')).toBeInTheDocument()
  vi.restoreAllMocks()
})

it('pinches to zoom in and out with two fingers, pans cleanly on one remaining finger, and never swipes on release', () => {
  render(<Viewer />)
  const stage = screen.getByTestId('image-stage')
  const inner = stage.firstElementChild as HTMLElement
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
  Object.defineProperty(inner, 'offsetWidth', { value: 400, configurable: true })
  Object.defineProperty(inner, 'offsetHeight', { value: 200, configurable: true })

  // Two fingers 100px apart around center (200, 200) spread to 300px apart -> scale 3
  fireEvent.pointerDown(stage, { clientX: 150, clientY: 200, pointerId: 1, pointerType: 'touch' })
  fireEvent.pointerDown(stage, { clientX: 250, clientY: 200, pointerId: 2, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 50, clientY: 200, pointerId: 1, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 350, clientY: 200, pointerId: 2, pointerType: 'touch' })
  expect(inner.style.transform).toContain('scale(3)')

  // Lift finger 2 and pan with finger 1 (no jump, and stays on slide 2)
  fireEvent.pointerUp(stage, { clientX: 350, clientY: 200, pointerId: 2, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 100, clientY: 230, pointerId: 1, pointerType: 'touch' })
  expect(inner.style.transform).toBe('translate3d(50px, 30px, 0) scale(3)')
  fireEvent.pointerUp(stage, { clientX: 100, clientY: 230, pointerId: 1, pointerType: 'touch' })
  expect(screen.getByText('2 / 3')).toBeInTheDocument()

  // Pinch back down below 1x -> snaps cleanly back to unzoomed without triggering a slide swipe
  fireEvent.pointerDown(stage, { clientX: 50, clientY: 200, pointerId: 3, pointerType: 'touch' })
  fireEvent.pointerDown(stage, { clientX: 350, clientY: 200, pointerId: 4, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 170, clientY: 200, pointerId: 3, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 230, clientY: 200, pointerId: 4, pointerType: 'touch' })
  fireEvent.pointerUp(stage, { clientX: 230, clientY: 200, pointerId: 4, pointerType: 'touch' })
  fireEvent.pointerMove(stage, { clientX: 10, clientY: 200, pointerId: 3, pointerType: 'touch' })
  fireEvent.pointerUp(stage, { clientX: 10, clientY: 200, pointerId: 3, pointerType: 'touch' })
  expect(inner.style.transform).toBe('')
  expect(screen.getByText('2 / 3')).toBeInTheDocument()
})

it('zooms on mouse wheel (pixel and line delta modes) and trackpad pinch (ctrl+wheel) and blocks native Safari gesture zoom, while leaving video untouched', () => {
  render(<Viewer />)
  const stage = screen.getByTestId('image-stage')
  const inner = stage.firstElementChild as HTMLElement
  const scaleOf = () => Number(/scale\(([^)]+)\)/.exec(inner.style.transform)?.[1] ?? '1')

  const horiz = new WheelEvent('wheel', { deltaX: 80, deltaY: -10, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, horiz)
  expect(horiz.defaultPrevented).toBe(false)
  expect(inner.style.transform).toBe('')

  const wheelIn = new WheelEvent('wheel', { deltaY: -100, deltaMode: 0, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheelIn)
  expect(wheelIn.defaultPrevented).toBe(true)
  expect(scaleOf()).toBeCloseTo(Math.exp(0.25), 4)

  const lineIn = new WheelEvent('wheel', { deltaY: -3, deltaMode: 1, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, lineIn)
  expect(lineIn.defaultPrevented).toBe(true)
  expect(scaleOf()).toBeCloseTo(Math.exp(0.49), 4)

  const wheelOut = new WheelEvent('wheel', { deltaY: 500, deltaMode: 0, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheelOut)
  expect(wheelOut.defaultPrevented).toBe(true)
  expect(inner.style.transform).toBe('')

  const wheel = new WheelEvent('wheel', { deltaY: -80, ctrlKey: true, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheel)
  expect(wheel.defaultPrevented).toBe(true)
  expect(inner.style.transform).toContain('scale(')

  const gesture = new Event('gesturestart', { cancelable: true })
  fireEvent(stage, gesture)
  expect(gesture.defaultPrevented).toBe(true)
})

it('never pinch-zooms or wheel-zooms a video slide', () => {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  render(<VideoViewer />)
  const video = placeVideo()
  const stage = screen.getByTestId('image-stage')
  const inner = stage.firstElementChild as HTMLElement

  const videoWheel = new WheelEvent('wheel', { deltaY: -100, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(video, videoWheel)
  expect(videoWheel.defaultPrevented).toBe(false)
  expect(inner.style.transform).toBe('')

  fireEvent.pointerDown(video, { clientX: 150, clientY: 100, pointerId: 1, pointerType: 'touch' })
  fireEvent.pointerDown(video, { clientX: 250, clientY: 100, pointerId: 2, pointerType: 'touch' })
  fireEvent.pointerMove(video, { clientX: 50, clientY: 100, pointerId: 1, pointerType: 'touch' })
  fireEvent.pointerMove(video, { clientX: 350, clientY: 100, pointerId: 2, pointerType: 'touch' })
  fireEvent.pointerUp(video, { clientX: 350, clientY: 100, pointerId: 2, pointerType: 'touch' })
  fireEvent.pointerUp(video, { clientX: 50, clientY: 100, pointerId: 1, pointerType: 'touch' })
  expect(inner.style.transform).toBe('')
  vi.restoreAllMocks()
})

it('zooms strictly in on two-finger spread and out on pinch together via TouchEvent even after lost capture', () => {
  render(<Viewer />)
  const stage = screen.getByTestId('image-stage')
  const inner = stage.firstElementChild as HTMLElement

  fireEvent.pointerDown(stage, { clientX: 40, clientY: 200, pointerId: 9, pointerType: 'touch' })
  fireEvent.lostPointerCapture(stage, { pointerId: 9, pointerType: 'touch' })

  const t1Start = touch(stage, 1, 150)
  const t2Start = touch(stage, 2, 250)
  fireEvent.touchStart(stage, { touches: [t1Start], changedTouches: [t1Start], targetTouches: [t1Start] })
  fireEvent.touchStart(stage, { touches: [t1Start, t2Start], changedTouches: [t2Start], targetTouches: [t1Start, t2Start] })

  // Spread apart (100px -> 300px): zoom IN to 3x
  const t1Wide = touch(stage, 1, 50)
  const t2Wide = touch(stage, 2, 350)
  fireEvent.touchMove(stage, { touches: [t1Wide, t2Wide], changedTouches: [t1Wide, t2Wide], targetTouches: [t1Wide, t2Wide] })
  expect(inner.style.transform).toContain('scale(3)')

  // Pinch together (300px -> 150px): zoom OUT to 1.5x
  const t1Narrow = touch(stage, 1, 125)
  const t2Narrow = touch(stage, 2, 275)
  fireEvent.touchMove(stage, { touches: [t1Narrow, t2Narrow], changedTouches: [t1Narrow, t2Narrow], targetTouches: [t1Narrow, t2Narrow] })
  expect(inner.style.transform).toContain('scale(1.5)')

  fireEvent.touchEnd(stage, { touches: [], changedTouches: [t1Narrow, t2Narrow], targetTouches: [] })
})

it('opens a save menu on touch long-press and downloads the image on Save image', async () => {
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
  URL.createObjectURL = vi.fn(() => 'blob:saved')
  URL.revokeObjectURL = vi.fn()

  function SrcViewer() {
    const [index, setIndex] = useState<number | null>(0)
    return (
      <ImageViewer
        count={1}
        index={index}
        onIndexChange={setIndex}
        onClose={() => setIndex(null)}
        title={() => 'Screenshot'}
        slide={() => <img src="blob:shot" alt="Screenshot" />}
      />
    )
  }

  render(<SrcViewer />)
  const stage = screen.getByTestId('image-stage')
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
