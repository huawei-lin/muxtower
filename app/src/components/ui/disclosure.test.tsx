import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it } from 'vitest'
import { Disclosure } from './disclosure'

function Harness({ initial = false }: { initial?: boolean }) {
  const [open, setOpen] = useState(initial)
  return (
    <Disclosure id="things" title="Things" open={open} onOpenChange={setOpen} aside={<span>beside</span>}>
      <p>inside</p>
    </Disclosure>
  )
}

it('is a heading button that controls its body, folded until pressed', () => {
  render(<Harness />)
  const toggle = screen.getByRole('button', { name: 'Things' })
  expect(screen.getByRole('heading', { level: 2, name: 'Things' })).toContainElement(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  const body = document.getElementById(toggle.getAttribute('aria-controls')!)
  expect(body).not.toBeNull()
  expect(screen.queryByText('inside')).toBeNull()
  expect(screen.getByText('beside')).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'Things' })).toHaveAttribute('id', 'things')

  fireEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(body).toContainElement(screen.getByText('inside'))
})

it('is a native button, focusable (the browser gives it Enter and Space; e2e/diagnostics.spec.ts presses them)', () => {
  render(<Harness />)
  const toggle = screen.getByRole('button', { name: 'Things' })
  expect(toggle.tagName).toBe('BUTTON')
  toggle.focus()
  expect(toggle).toHaveFocus()
})
