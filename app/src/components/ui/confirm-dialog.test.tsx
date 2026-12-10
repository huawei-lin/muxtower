import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { forgetKeyboard } from '@/lib/use-key-hints'
import { ConfirmDialog, type ConfirmWeight } from './confirm-dialog'
import { Input } from './input'

const real = window.matchMedia
beforeEach(() => forgetKeyboard())
afterEach(() => {
  window.matchMedia = real
})

/** As if the device had a mouse or trackpad (`(any-pointer: fine)`), or a finger only. */
function pointer(fine: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: query === '(any-pointer: fine)' ? fine : false, media: query, addEventListener: () => {}, removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia // prettier-ignore
}

function open(weight: ConfirmWeight, children?: React.ReactNode) {
  const onConfirm = vi.fn()
  const onCancel = vi.fn()
  render(
    <ConfirmDialog weight={weight} title="Archive build?" action="Archive" onConfirm={onConfirm} onCancel={onCancel}>
      {children}
    </ConfirmDialog>,
  )
  return { onConfirm, onCancel, dialog: screen.getByRole('alertdialog', { name: 'Archive build?' }) }
}

const action = () => screen.getByRole('button', { name: /^Archive/ })
const cancel = () => screen.getByRole('button', { name: 'Cancel' })

it('a normal one opens on its action, and Enter confirms it', () => {
  const { onConfirm, onCancel } = open('normal')
  expect(action()).toHaveFocus()
  expect(action()).toHaveAttribute('aria-keyshortcuts', 'Enter')
  fireEvent.keyDown(action(), { key: 'Enter', code: 'Enter' })
  expect(onConfirm).toHaveBeenCalledTimes(1)
  expect(onCancel).not.toHaveBeenCalled()
})

it('a normal one: Enter from the dialog itself confirms too, Enter on Cancel cancels', () => {
  const { onConfirm, dialog } = open('normal')
  fireEvent.keyDown(dialog, { key: 'Enter', code: 'Enter' })
  expect(onConfirm).toHaveBeenCalledTimes(1)
  // Enter on Cancel is Cancel's own (the browser presses it): nothing confirmed
  const press = fireEvent.keyDown(cancel(), { key: 'Enter', code: 'Enter' })
  expect(press).toBe(true) // not taken
  expect(onConfirm).toHaveBeenCalledTimes(1)
})

it('a destructive one opens on Cancel; Enter does not confirm, Ctrl+Enter does', () => {
  const { onConfirm, onCancel, dialog } = open('destructive')
  expect(cancel()).toHaveFocus()
  expect(onCancel).not.toHaveBeenCalled()
  fireEvent.keyDown(dialog, { key: 'Enter', code: 'Enter' })
  fireEvent.keyDown(action(), { key: 'Enter', code: 'Enter' }) // not even on the action itself
  expect(onConfirm).not.toHaveBeenCalled()
  fireEvent.keyDown(cancel(), { key: 'Enter', code: 'Enter', ctrlKey: true }) // this test's platform is not a Mac
  expect(onConfirm).toHaveBeenCalledTimes(1)
  expect(action()).toHaveAttribute('aria-keyshortcuts', 'Control+Enter')
})

it('Escape cancels, either weight', () => {
  for (const weight of ['normal', 'destructive'] as const) {
    const { onConfirm, onCancel, dialog } = open(weight)
    fireEvent.keyDown(dialog, { key: 'Escape', code: 'Escape' })
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onConfirm).not.toHaveBeenCalled()
    cleanup()
  }
})

it('never confirms on an Enter that picks an IME candidate', () => {
  const { onConfirm } = open('normal')
  fireEvent.keyDown(action(), { key: 'Enter', code: 'Enter', isComposing: true })
  fireEvent.keyDown(action(), { key: 'Enter', code: 'Enter', keyCode: 229 })
  fireEvent.keyDown(action(), { key: 'Enter', code: 'Enter', ctrlKey: true, isComposing: true })
  expect(onConfirm).not.toHaveBeenCalled()
})

it('Enter in a field keeps its meaning where there are several; a single-field form submits on it', () => {
  const two = open(
    'normal',
    <>
      <Input aria-label="Name" />
      <textarea aria-label="Note" />
    </>,
  )
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Name' }), { key: 'Enter', code: 'Enter' })
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Note' }), { key: 'Enter', code: 'Enter' })
  expect(two.onConfirm).not.toHaveBeenCalled()
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Note' }), { key: 'Enter', code: 'Enter', ctrlKey: true })
  expect(two.onConfirm).toHaveBeenCalledTimes(1)
  cleanup()

  const one = open('normal', <Input aria-label="Name" />)
  const field = screen.getByRole('textbox', { name: 'Name' })
  fireEvent.keyDown(field, { key: 'Enter', code: 'Enter', isComposing: true }) // a candidate picked
  expect(one.onConfirm).not.toHaveBeenCalled()
  fireEvent.keyDown(field, { key: 'Enter', code: 'Enter' })
  expect(one.onConfirm).toHaveBeenCalledTimes(1)
})

it('does not confirm again while its action is under way, and gives the action the focus back after', () => {
  const onConfirm = vi.fn()
  const progress = (isPending: boolean) => ({ isPending, error: isPending ? null : new Error('refused') })
  const dialog = (isPending: boolean) => (
    <ConfirmDialog
      weight="normal"
      title="Archive build?"
      action="Archive"
      progress={progress(isPending)}
      onConfirm={onConfirm}
      onCancel={() => {}}
    />
  )
  const { rerender } = render(dialog(true))
  fireEvent.keyDown(screen.getByRole('alertdialog'), { key: 'Enter', code: 'Enter' })
  expect(onConfirm).not.toHaveBeenCalled()
  ;(document.activeElement as HTMLElement | null)?.blur() // a disabled button loses the focus
  rerender(dialog(false))
  expect(action()).toHaveFocus()
  expect(screen.getByText('refused')).toBeInTheDocument()
})

it('Cancel forgets a failure, so it is not shown when asked again', () => {
  const reset = vi.fn()
  const onCancel = vi.fn()
  render(
    <ConfirmDialog
      weight="destructive"
      title="Delete build?"
      action="Delete"
      progress={{ isPending: false, error: new Error('refused'), reset }}
      onConfirm={() => {}}
      onCancel={onCancel}
    />,
  )
  fireEvent.keyDown(screen.getByRole('alertdialog'), { key: 'Escape', code: 'Escape' })
  expect(reset).toHaveBeenCalledTimes(1)
  expect(onCancel).toHaveBeenCalledTimes(1)
})

it("only the weight's own Enter confirms: not Shift, Alt or the numpad's on a destructive action", () => {
  const { onConfirm } = open('destructive')
  for (const press of [
    { key: 'Enter', code: 'Enter', shiftKey: true },
    { key: 'Enter', code: 'Enter', altKey: true },
    { key: 'Enter', code: 'NumpadEnter' },
  ]) {
    const passed = fireEvent.keyDown(action(), press)
    expect(passed).toBe(false) // taken: the browser does not press the action either
  }
  expect(onConfirm).not.toHaveBeenCalled()
  fireEvent.keyDown(action(), { key: 'Enter', code: 'NumpadEnter', ctrlKey: true })
  expect(onConfirm).toHaveBeenCalledTimes(1)
})

it("the numpad's Enter confirms a normal one; Shift+Enter does not", () => {
  const { onConfirm } = open('normal')
  fireEvent.keyDown(action(), { key: 'Enter', code: 'Enter', shiftKey: true })
  expect(onConfirm).not.toHaveBeenCalled()
  fireEvent.keyDown(action(), { key: 'Enter', code: 'NumpadEnter' })
  expect(onConfirm).toHaveBeenCalledTimes(1)
})

it('shows its key on the action with a mouse or trackpad, none on a touch-only device', () => {
  pointer(true)
  open('normal')
  expect(action().querySelector('kbd')?.textContent).toBe('↵')
  cleanup()
  open('destructive')
  expect(action().querySelector('kbd')?.textContent).toBe('Ctrl+↵')
  cleanup()

  pointer(false)
  open('normal')
  expect(action().querySelector('kbd')).toBeNull()
})

it('shows its key on a touch device once a keyboard is used (a key pressed outside a text field)', () => {
  pointer(false)
  open('normal')
  expect(action().querySelector('kbd')).toBeNull()
  act(() => void fireEvent.keyDown(document.body, { key: 'Tab', code: 'Tab' }))
  expect(action().querySelector('kbd')?.textContent).toBe('↵')
})

it('an on-screen keyboard typing in a field shows no key', () => {
  pointer(false)
  open('normal', <Input aria-label="Name" />)
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Name' }), { key: 'a', code: 'KeyA' })
  expect(action().querySelector('kbd')).toBeNull()
})
