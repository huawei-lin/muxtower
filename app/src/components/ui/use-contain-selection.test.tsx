import { fireEvent, render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { SELECTING_ATTR, SELECTING_IN_ATTR, useContainSelection } from './use-contain-selection'

function Page() {
  const scope = useRef<HTMLDivElement>(null)
  useContainSelection(scope)
  return (
    <>
      <p>The list beside it</p>
      <div ref={scope} data-testid="scope">
        <p>What the agent wrote</p>
      </div>
    </>
  )
}

const html = () => document.documentElement
const press = (el: Element, init: PointerEventInit = {}) => fireEvent.pointerDown(el, { button: 0, pointerType: 'mouse', ...init })

describe('useContainSelection', () => {
  afterEach(() => html().removeAttribute(SELECTING_ATTR))

  it('marks the page and the scope while a press that started in it lasts', () => {
    render(<Page />)
    press(screen.getByText('What the agent wrote'))
    expect(html().hasAttribute(SELECTING_ATTR)).toBe(true)
    expect(screen.getByTestId('scope').hasAttribute(SELECTING_IN_ATTR)).toBe(true)
    fireEvent.pointerUp(document)
    expect(html().hasAttribute(SELECTING_ATTR)).toBe(false)
    expect(screen.getByTestId('scope').hasAttribute(SELECTING_IN_ATTR)).toBe(false)
  })

  it('ends on a cancelled press and when the window loses focus', () => {
    render(<Page />)
    press(screen.getByText('What the agent wrote'))
    fireEvent.pointerCancel(document)
    expect(html().hasAttribute(SELECTING_ATTR)).toBe(false)
    press(screen.getByText('What the agent wrote'))
    fireEvent.blur(window)
    expect(html().hasAttribute(SELECTING_ATTR)).toBe(false)
  })

  it('leaves presses outside it, other buttons and fingers alone', () => {
    render(<Page />)
    press(screen.getByText('The list beside it'))
    press(screen.getByText('What the agent wrote'), { button: 2 })
    press(screen.getByText('What the agent wrote'), { pointerType: 'touch' })
    expect(html().hasAttribute(SELECTING_ATTR)).toBe(false)
  })

  it('lets go of the page when it unmounts mid-press', () => {
    const { unmount } = render(<Page />)
    press(screen.getByText('What the agent wrote'))
    unmount()
    expect(html().hasAttribute(SELECTING_ATTR)).toBe(false)
  })
})
