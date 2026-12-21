import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { SettingView } from '@/lib/api/types'
import { SettingControl, isWide } from './setting-control'

const view = (over: Partial<SettingView>): SettingView =>
  ({
    key: 'x.y', label: 'Thing', help: '', section: 'S', group: 'g', kind: 'text', applies: 'now', value: null, default: null,
    source: 'default', pending: false, choices: [], hub_only: false, more: false, hidden: false, switch_off: null, switch_on: null,
    ...over,
  }) as SettingView // prettier-ignore

const draw = (over: Partial<SettingView>) => {
  const onChange = vi.fn()
  render(<SettingControl setting={view(over)} busy={false} onChange={onChange} />)
  return onChange
}

it('a yes/no is a switch', () => {
  const change = draw({ kind: 'bool', value: false })
  fireEvent.click(screen.getByRole('switch', { name: 'Thing' }))
  expect(change).toHaveBeenCalledWith(true)
})

it('up to three choices are buttons, more a list, each with its label', () => {
  const change = draw({ kind: 'choice', value: 'a', choices: ['a', 'b', 'c'], choice_labels: ['Ay', 'Bee', ''] })
  expect(screen.getAllByRole('radio').map((r) => r.textContent)).toEqual(['Ay', 'Bee', 'c'])
  fireEvent.click(screen.getByRole('radio', { name: 'Bee' }))
  expect(change).toHaveBeenCalledWith('b')
  draw({ kind: 'choice', value: 'a', choices: ['a', 'b', 'c', 'd'], label: 'Many' })
  expect(screen.getByRole('combobox', { name: 'Many' })).toBeInTheDocument()
})

it('a choice with an off is a switch, and while on its other choices beside it; on picks switch_on', () => {
  const change = draw({ kind: 'choice', value: 'off', choices: ['off', 'low', 'high'], switch_off: 'off', switch_on: 'high' })
  expect(screen.queryByRole('radiogroup')).toBeNull()
  fireEvent.click(screen.getByRole('switch', { name: 'Thing' }))
  expect(change).toHaveBeenCalledWith('high')
  draw({ kind: 'choice', value: 'low', choices: ['off', 'low', 'high'], switch_off: 'off', label: 'On one' })
  expect(screen.getAllByRole('radio').map((r) => r.textContent)).toEqual(['low', 'high'])
})

it('per runtime: a list each, the default by none; a pick sends the whole mapping', () => {
  const change = draw({
    kind: 'per_runtime',
    value: { a: 'm1' },
    runtime_choices: { a: ['m1', 'm2'], b: ['m3'] },
    runtime_labels: { a: 'Agent A' },
  })
  fireEvent.change(screen.getByRole('combobox', { name: 'Thing: b' }), { target: { value: 'm3' } })
  expect(change).toHaveBeenCalledWith({ a: 'm1', b: 'm3' })
  fireEvent.change(screen.getByRole('combobox', { name: 'Thing: Agent A' }), { target: { value: '' } })
  expect(change).toHaveBeenLastCalledWith({})
})

it('a number is sent once typed, empty as the default; a long text on leaving it', () => {
  const change = draw({ kind: 'number', value: 5 })
  const box = screen.getByRole('textbox', { name: 'Thing' })
  fireEvent.change(box, { target: { value: '7' } })
  expect(change).not.toHaveBeenCalled()
  fireEvent.keyDown(box, { key: 'Enter' })
  expect(change).toHaveBeenCalledWith(7)
  const long = draw({ kind: 'multiline', value: 'old', label: 'Prompt' })
  const area = screen.getByRole('textbox', { name: 'Prompt' })
  fireEvent.change(area, { target: { value: ' new ' } })
  fireEvent.blur(area)
  expect(long).toHaveBeenCalledWith('new')
})

it('a row of choice buttons with long labels goes under its label when narrow; short ones stay beside it', () => {
  const long = {
    kind: 'choice' as const,
    choices: ['needs', 'all', 'off'],
    choice_labels: ['When it needs me', 'Like any session', 'Silent'],
  }
  expect(isWide(view(long))).toBe(true)
  expect(isWide(view({ kind: 'choice', choices: ['ask', 'auto', 'off'] }))).toBe(false)
  expect(isWide(view({ ...long, choices: [...long.choices, 'more'] }))).toBe(false) // a list, not buttons
  expect(isWide(view({ ...long, switch_off: 'off' }))).toBe(false) // a switch with its choices beside it
  expect(isWide(view({ kind: 'multiline' }))).toBe(true)
  expect(isWide(view({ kind: 'text' }))).toBe(false)
})

it('shows the terminal menu for each agent and submits the original ids', () => {
  const change = draw({
    key: 'launch.mode',
    kind: 'per_runtime',
    value: { b: 'legacy' },
    runtime_choices: { a: ['read', 'ask', 'legacy'], b: ['ask', 'legacy'], c: [] },
    runtime_modes: {
      a: [
        { id: 'read', dangerous: false, label: 'Read Only', menu_order: 2 },
        { id: 'ask', dangerous: false, label: 'Ask for approval', menu_order: 1 },
        { id: 'legacy', dangerous: false, label: 'Legacy', menu_order: 0 },
      ],
      b: [
        { id: 'ask', dangerous: false, label: 'Manual' },
        { id: 'legacy', dangerous: false, label: 'Saved custom mode', menu_order: 0 },
      ],
    },
  })
  const a = screen.getByRole('combobox', { name: 'Thing: a' })
  const b = screen.getByRole('combobox', { name: 'Thing: b' })
  expect([...a.querySelectorAll('option')].map((o) => o.textContent)).toEqual(["Agent's default", 'Ask for approval', 'Read Only'])
  expect(b).toHaveDisplayValue('Saved custom mode')
  expect(b).toHaveTextContent('Manual')
  expect(screen.queryByRole('combobox', { name: 'Thing: c' })).toBeNull()
  fireEvent.change(a, { target: { value: 'read' } })
  expect(change).toHaveBeenCalledWith({ a: 'read', b: 'legacy' })
})
