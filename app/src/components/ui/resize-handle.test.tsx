import { fireEvent, render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ResizeHandle } from './resize-handle'

function Harness({
  initialWidth = 240,
  edge,
  value = null,
  min = 180,
  max = 420,
  maxWidth,
  onCommit = vi.fn(),
  onReset = vi.fn(),
}: {
  initialWidth?: number
  edge?: 'right' | 'left'
  value?: number | null
  min?: number
  max?: number
  maxWidth?: () => number
  onCommit?: (w: number) => void
  onReset?: () => void
}) {
  const paneRef = useRef<HTMLDivElement>(null)
  return (
    <div
      ref={(node) => {
        paneRef.current = node
        if (node) {
          node.getBoundingClientRect = () =>
            ({
              x: 0,
              y: 0,
              top: 0,
              left: 0,
              right: initialWidth,
              bottom: 600,
              width: initialWidth,
              height: 600,
              toJSON: () => ({}),
            }) as DOMRect
        }
      }}
      data-testid="pane"
      style={value !== null ? { width: `clamp(${min}px, ${value}px, ${max}px)` } : undefined}
    >
      <ResizeHandle
        target={paneRef}
        label="Resize sidebar"
        edge={edge}
        value={value}
        min={min}
        max={max}
        maxWidth={maxWidth}
        onCommit={onCommit}
        onReset={onReset}
      />
    </div>
  )
}

describe('ResizeHandle', () => {
  it('drags smoothly, clamps to min and dynamic max, and commits on release', () => {
    const onCommit = vi.fn()
    render(<Harness initialWidth={240} maxWidth={() => 360} onCommit={onCommit} />)
    const pane = screen.getByTestId('pane')
    const handle = screen.getByRole('separator', { name: 'Resize sidebar' })

    expect(handle).toHaveAttribute('aria-orientation', 'vertical')
    expect(handle).toHaveAttribute('aria-valuemin', '180')
    expect(handle).toHaveAttribute('aria-valuemax', '420')

    fireEvent.pointerDown(handle, { pointerId: 1, button: 0, clientX: 240 })
    expect(handle).toHaveAttribute('data-dragging', 'true')
    expect(document.body.style.cursor).toBe('col-resize')
    expect(document.body.style.userSelect).toBe('none')

    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 300 })
    expect(pane.style.width).toBe('300px')
    expect(handle).toHaveAttribute('aria-valuenow', '300')
    expect(onCommit).not.toHaveBeenCalled()

    // Exceeds dynamic max (360) -> clamped to 360.
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 500 })
    expect(pane.style.width).toBe('360px')

    // Below min (180) -> clamped to 180.
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 50 })
    expect(pane.style.width).toBe('180px')

    // Back to 310 and release -> commits once and restores body styles.
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 310 })
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 310 })
    expect(onCommit).toHaveBeenCalledTimes(1)
    expect(onCommit).toHaveBeenCalledWith(310)
    expect(handle).not.toHaveAttribute('data-dragging')
    expect(document.body.style.cursor).toBe('')
    expect(document.body.style.userSelect).toBe('')
  })

  it('ignores non-primary mouse buttons and clicks without movement', () => {
    const onCommit = vi.fn()
    render(<Harness initialWidth={240} onCommit={onCommit} />)
    const handle = screen.getByRole('separator', { name: 'Resize sidebar' })

    fireEvent.pointerDown(handle, { pointerId: 1, pointerType: 'mouse', button: 2, clientX: 240 })
    expect(handle).not.toHaveAttribute('data-dragging')

    fireEvent.pointerDown(handle, { pointerId: 2, button: 0, clientX: 240 })
    fireEvent.pointerUp(handle, { pointerId: 2, clientX: 240 })
    expect(onCommit).not.toHaveBeenCalled()
  })

  it('cancels an active drag on Escape and restores the previous inline width', () => {
    const onCommit = vi.fn()
    render(<Harness initialWidth={260} value={260} onCommit={onCommit} />)
    const pane = screen.getByTestId('pane')
    const before = pane.style.width
    const handle = screen.getByRole('separator', { name: 'Resize sidebar' })

    fireEvent.pointerDown(handle, { pointerId: 1, button: 0, clientX: 260 })
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 340 })
    expect(pane.style.width).toBe('340px')

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(pane.style.width).toBe(before)
    expect(handle).not.toHaveAttribute('data-dragging')
    expect(document.body.style.cursor).toBe('')
    expect(onCommit).not.toHaveBeenCalled()
  })

  it('resets on double-click and supports keyboard arrows, Shift+arrow, and Home', () => {
    const onCommit = vi.fn()
    const onReset = vi.fn()
    render(<Harness initialWidth={240} value={240} onCommit={onCommit} onReset={onReset} />)
    const handle = screen.getByRole('separator', { name: 'Resize sidebar' })

    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(onCommit).toHaveBeenLastCalledWith(256)

    fireEvent.keyDown(handle, { key: 'ArrowLeft', shiftKey: true })
    expect(onCommit).toHaveBeenLastCalledWith(192)

    fireEvent.keyDown(handle, { key: 'Home' })
    expect(onReset).toHaveBeenCalledTimes(1)

    fireEvent.doubleClick(handle)
    expect(onReset).toHaveBeenCalledTimes(2)
  })

  it('restores the responsive clamp style when dragged back to the same saved width, and cleans up on cancel or unmount', () => {
    const onCommit = vi.fn()
    const { unmount } = render(<Harness initialWidth={260} value={260} onCommit={onCommit} />)
    const pane = screen.getByTestId('pane')
    const responsiveStyle = pane.style.width
    const handle = screen.getByRole('separator', { name: 'Resize sidebar' })

    // Drag away and back to the exact saved value: responsive clamp expression is preserved.
    fireEvent.pointerDown(handle, { pointerId: 1, button: 0, clientX: 260 })
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 300 })
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 260 })
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 260 })
    expect(pane.style.width).toBe(responsiveStyle)
    expect(onCommit).toHaveBeenCalledWith(260)

    // pointercancel restores previous inline style and body state.
    fireEvent.pointerDown(handle, { pointerId: 2, button: 0, clientX: 260 })
    fireEvent.pointerMove(handle, { pointerId: 2, clientX: 320 })
    fireEvent.pointerCancel(handle, { pointerId: 2 })
    expect(pane.style.width).toBe(responsiveStyle)
    expect(document.body.style.cursor).toBe('')
    expect(document.body.style.userSelect).toBe('')

    // Unmounting mid-drag restores document.body cursor and userSelect.
    fireEvent.pointerDown(handle, { pointerId: 3, button: 0, clientX: 260 })
    expect(document.body.style.cursor).toBe('col-resize')
    unmount()
    expect(document.body.style.cursor).toBe('')
    expect(document.body.style.userSelect).toBe('')
  })

  it('supports dragging and arrow keys on a trailing panel left edge', () => {
    const onCommit = vi.fn()
    render(<Harness initialWidth={380} edge="left" value={380} min={280} max={720} onCommit={onCommit} />)
    const pane = screen.getByTestId('pane')
    const handle = screen.getByRole('separator', { name: 'Resize sidebar' })

    // Dragging the left edge leftward (smaller clientX) widens a right-side panel.
    fireEvent.pointerDown(handle, { pointerId: 1, button: 0, clientX: 600 })
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 520 })
    expect(pane.style.width).toBe('460px')
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 520 })
    expect(onCommit).toHaveBeenLastCalledWith(460)

    // ArrowLeft widens (moves left edge leftward), ArrowRight narrows (moves left edge rightward).
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(onCommit).toHaveBeenLastCalledWith(396)
    fireEvent.keyDown(handle, { key: 'ArrowRight', shiftKey: true })
    expect(onCommit).toHaveBeenLastCalledWith(332)
  })

  it('tracks touch drags via window events and marks data-own-swipe so parent swipes ignore it', () => {
    const onCommit = vi.fn()
    render(<Harness initialWidth={240} onCommit={onCommit} />)
    const pane = screen.getByTestId('pane')
    const handle = screen.getByRole('separator', { name: 'Resize sidebar' })

    expect(handle).toHaveAttribute('data-own-swipe')
    fireEvent.pointerDown(handle, { pointerId: 7, pointerType: 'touch', isPrimary: true, clientX: 240 })
    fireEvent.pointerMove(window, { pointerId: 7, pointerType: 'touch', clientX: 320 })
    expect(pane.style.width).toBe('320px')
    fireEvent.pointerUp(window, { pointerId: 7, pointerType: 'touch', clientX: 320 })
    expect(onCommit).toHaveBeenCalledWith(320)
  })
})
