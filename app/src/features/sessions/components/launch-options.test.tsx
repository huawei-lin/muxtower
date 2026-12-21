import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { RuntimeInfo } from '@/lib/api/types'
import { splitArgs } from '../model/launch'
import { LaunchOptions } from './launch-options'

const claude = {
  name: 'claude-code', binary: 'claude', available: true, has_hooks: true, headless: false, default_mode: 'agent',
  permission_modes: [
    { id: 'plan', label: 'Plan first', dangerous: false },
    { id: 'bypassPermissions', label: 'Bypass permissions', dangerous: true },
  ],
} as RuntimeInfo // prettier-ignore

describe('how a new session starts', () => {
  it('splits extra arguments as a shell would', () => {
    expect(splitArgs('--model opus --append-system-prompt "be brief"')).toEqual(['--model', 'opus', '--append-system-prompt', 'be brief'])
    expect(splitArgs('  ')).toEqual([])
  })

  it('offers the runtime’s own modes, the agent’s default first, and warns of one that asks nothing', () => {
    let chosen: string | null = null
    const { rerender } = render(<LaunchOptions runtime={claude} mode={null} onMode={(m) => (chosen = m)} extra="" onExtra={() => {}} />)
    const select = screen.getByRole('combobox', { name: 'Permission mode' })
    expect([...select.querySelectorAll('option')].map((o) => o.value)).toEqual(['agent', 'plan', 'bypassPermissions'])
    expect(screen.queryByText(/without asking you/)).toBeNull()
    fireEvent.change(select, { target: { value: 'bypassPermissions' } })
    expect(chosen).toBe('bypassPermissions')
    rerender(<LaunchOptions runtime={claude} mode="bypassPermissions" onMode={() => {}} extra="" onExtra={() => {}} />)
    expect(screen.getByText(/without asking you/)).toBeInTheDocument()
  })
})

it('orders the terminal presets without changing the permission ranking or losing a saved custom default', () => {
  const runtime = {
    ...claude,
    permission_modes: [
      { id: 'read', dangerous: false, label: 'Read Only', menu_order: 2 },
      { id: 'ask', dangerous: false, label: 'Ask for approval', menu_order: 1 },
      { id: 'legacy', dangerous: false, label: 'Legacy', menu_order: 0 },
    ],
  }
  const props = { mode: null, onMode: () => {}, extra: '', onExtra: () => {} }
  const { rerender } = render(<LaunchOptions runtime={runtime} {...props} />)
  const select = screen.getByRole('combobox', { name: 'Permission mode' })
  expect([...select.querySelectorAll('option')].map((o) => o.textContent)).toEqual(["Agent's default", 'Ask for approval', 'Read Only'])
  expect(runtime.permission_modes[0].id).toBe('read')
  rerender(<LaunchOptions runtime={{ ...runtime, default_mode: 'legacy' }} {...props} />)
  expect(select).toHaveValue('legacy')
})
