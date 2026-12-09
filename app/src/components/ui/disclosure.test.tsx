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

it('names its region and its toggle by `label` where the title repeats', () => {
  render(
    <>
      <Disclosure id="a" title="Details" label="Log details" level={3} open={false} onOpenChange={() => {}}>
        <p>a</p>
      </Disclosure>
      <Disclosure id="b" title="Details" label="Usage details" level={3} open={false} onOpenChange={() => {}}>
        <p>b</p>
      </Disclosure>
    </>,
  )
  expect(screen.getByRole('region', { name: 'Log details' })).toHaveAttribute('id', 'a')
  expect(screen.getByRole('region', { name: 'Usage details' })).toHaveAttribute('id', 'b')
  expect(screen.getByRole('button', { name: 'Usage details' })).toHaveAttribute('aria-controls', 'b-body')
})
