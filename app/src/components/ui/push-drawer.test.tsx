import { act, fireEvent, render, screen } from '@testing-library/react'
import { useRef, useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { Drawer } from './drawer'
import type { Pull } from './gesture'

let pull: Pull | null = null

function Page({ open: initial = false, onOpenChange = () => {} }: { open?: boolean; onOpenChange?: (open: boolean) => void }) {
  const content = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(initial)
  return (
    <>
      <Drawer
        drawer
        open={open}
        onOpenChange={(next) => {
          setOpen(next)
          onOpenChange(next)
        }}
        onPull={(p) => (pull = p)}
        label="Navigation"
        push={content}
      >
        <nav>sidebar</nav>
      </Drawer>
      <div ref={content} data-testid="content" style={{ width: '390px' }}>
        the list
      </div>
      <button onClick={() => setOpen(true)}>open</button>
    </>
  )
}

const panelWidth = () => Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get: () => 288 })

afterEach(() => {
  delete (HTMLElement.prototype as unknown as Record<string, unknown>).offsetWidth
  vi.unstubAllGlobals()
  pull = null
})

it('opening and closing slide the page beside it by a transform, never changing its width', () => {
  panelWidth()
  render(<Page />)
  const content = screen.getByTestId('content')
  fireEvent.click(screen.getByRole('button', { name: 'open' }))
  expect(content.style.transform).toBe('translateX(288px)')
  expect(content.style.width).toBe('390px') // the same: a terminal in it is not fitted again
  fireEvent.click(document.querySelector('[aria-hidden].fixed')!) // the strip of the page that shows: closes
  expect(content.style.transform).toBe('')
  expect(content.style.width).toBe('390px')
})

it('a drag moves the drawer and the page together, with the finger', () => {
  panelWidth()
  render(<Page />)
  const content = screen.getByTestId('content')
  const panel = screen.getByRole('dialog', { name: 'Navigation', hidden: true })
  act(() => pull!.move(100))
  expect(panel.style.translate).toBe('-188px')
  expect(content.style.transform).toBe('translateX(100px)')
  expect(content.style.willChange).toBe('transform') // while the finger has it
  expect(content.style.transition).toBe('none')
  act(() => pull!.end(250, 0.5)) // far and quick enough: it opens
  expect(content.style.transform).toBe('translateX(288px)')
})

it('a resizable push drawer shifts the pushed page in lockstep while dragged', () => {
  panelWidth()
  const onCommit = vi.fn()
  function ResizablePage() {
    const content = useRef<HTMLDivElement>(null)
    const [width, setWidth] = useState<number | null>(null)
    return (
      <>
        <Drawer
          drawer
          open
          onOpenChange={() => {}}
          label="Navigation"
          push={content}
          resize={{
            value: width,
            min: 180,
            max: 420,
            widthCss: (w) => `${w}px`,
            onCommit: (w) => {
              onCommit(w)
              setWidth(w)
            },
            onReset: () => setWidth(null),
          }}
        >
          <nav>sidebar</nav>
        </Drawer>
        <div ref={content} data-testid="content" style={{ width: '390px' }}>
          the list
        </div>
      </>
    )
  }
  render(<ResizablePage />)
  const panel = screen.getByRole('dialog', { name: 'Navigation' })
  panel.getBoundingClientRect = () =>
    ({ x: 0, y: 0, top: 0, left: 0, right: 288, bottom: 800, width: 288, height: 800, toJSON: () => ({}) }) as DOMRect
  const content = screen.getByTestId('content')
  const handle = screen.getByRole('separator', { name: 'Resize navigation' })

  fireEvent.pointerDown(handle, { pointerId: 1, pointerType: 'touch', isPrimary: true, clientX: 288 })
  fireEvent.pointerMove(window, { pointerId: 1, pointerType: 'touch', clientX: 340 })
  expect(panel.style.width).toBe('340px')
  expect(content.style.transform).toBe('translateX(340px)')
  fireEvent.pointerUp(window, { pointerId: 1, pointerType: 'touch', clientX: 340 })
  expect(onCommit).toHaveBeenCalledWith(340)
})

it('with reduced motion it shows and hides, without sliding', () => {
  panelWidth()
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.includes('reduce'),
    media: query,
    addEventListener() {},
    removeEventListener() {},
  }))
  render(<Page />)
  const content = screen.getByTestId('content')
  fireEvent.click(screen.getByRole('button', { name: 'open' }))
  expect(content.style.transition).toBe('none')
  expect(content.style.transform).toBe('translateX(288px)')
})

it('once shut and done sliding, paints nothing (no sliver of its border at the edge); the page is left untransformed', () => {
  panelWidth()
  render(<Page />)
  const panel = screen.getByRole('dialog', { name: 'Navigation', hidden: true })
  const content = screen.getByTestId('content')
  expect(panel).toHaveClass('invisible') // shut from the start
  fireEvent.click(screen.getByRole('button', { name: 'open' }))
  expect(panel).not.toHaveClass('invisible')
  expect(panel).not.toHaveClass('-translate-x-full')
  fireEvent.click(document.querySelector('[aria-hidden].fixed')!) // close
  expect(panel).toHaveClass('-translate-x-full')
  expect(panel).not.toHaveClass('invisible') // still sliding away: seen going
  expect(content.style.transform).toBe('')
  fireEvent.transitionEnd(panel, { propertyName: 'translate' })
  expect(panel).toHaveClass('invisible')
  expect(content.style.transform).toBe('')
})

it('shows while a finger pulls it in from shut, and is hidden again if let go shut', () => {
  vi.useFakeTimers()
  panelWidth()
  render(<Page />)
  const panel = screen.getByRole('dialog', { name: 'Navigation', hidden: true })
  act(() => pull!.move(40))
  expect(panel.style.visibility).toBe('visible') // over the class that hides it
  act(() => pull!.end(40, 0)) // not far enough: back shut
  act(() => void vi.advanceTimersByTime(1000))
  expect(panel.style.visibility).toBe('')
  expect(panel).toHaveClass('invisible')
  vi.useRealTimers()
})

it('Esc closes only the drawer on top: one left inert under another keeps still', () => {
  const under = vi.fn()
  render(
    <div inert>
      <Drawer drawer open onOpenChange={under} label="Sessions">
        <p>the list</p>
      </Drawer>
    </div>,
  )
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(under).not.toHaveBeenCalled()
})

// Was e2e/layout.spec.ts ("no blank column after …"): the sidebar docked again while its drawer was open (a
// wider layout picked, Alt+F, the window widened) must put back the page it pushed aside.
it('gone while open (docked again), or no longer a drawer, puts the page it pushed back', () => {
  panelWidth()
  function Docking() {
    const content = useRef<HTMLDivElement>(null)
    const [mode, setMode] = useState<'drawer' | 'docked' | 'gone'>('drawer')
    return (
      <>
        {mode !== 'gone' && (
          <Drawer drawer={mode === 'drawer'} open onOpenChange={() => {}} label="Navigation" push={content}>
            <nav>sidebar</nav>
          </Drawer>
        )}
        <div ref={content} data-testid="content">
          the list
        </div>
        <button onClick={() => setMode('docked')}>dock</button>
        <button onClick={() => setMode('gone')}>remove</button>
        <button onClick={() => setMode('drawer')}>drawer</button>
      </>
    )
  }
  render(<Docking />)
  const content = screen.getByTestId('content')
  expect(content.style.transform).toBe('translateX(288px)')
  fireEvent.click(screen.getByRole('button', { name: 'dock' }))
  expect(content.style.transform).toBe('')
  fireEvent.click(screen.getByRole('button', { name: 'drawer' }))
  expect(content.style.transform).toBe('translateX(288px)')
  fireEvent.click(screen.getByRole('button', { name: 'remove' }))
  expect(content.style.transform).toBe('')
  expect(content.style.transition).toBe('')
})
