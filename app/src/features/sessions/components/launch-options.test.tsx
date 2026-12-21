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

  it('places concrete model and effort selectors inside Advanced without generic default options', () => {
    const withModels = {
      ...claude,
      supports_model: true,
      models: [
        { id: 'opus', label: 'Opus' },
        { id: 'sonnet', label: 'Sonnet' },
      ],
      default_model: 'opus',
      effort_levels: [
        { id: 'low', label: 'Low' },
        { id: 'high', label: 'High' },
      ],
      default_effort: 'high',
    } as RuntimeInfo
    let pickedModel: string | null = null
    let pickedEffort: string | null = null
    render(
      <LaunchOptions
        runtime={withModels}
        mode={null}
        onMode={() => {}}
        model={null}
        onModel={(m) => (pickedModel = m)}
        effort={null}
        onEffort={(e) => (pickedEffort = e)}
        extra=""
        onExtra={() => {}}
      />,
    )
    const advanced = screen.getByText('Advanced').closest('details')
    expect(advanced).not.toBeNull()
    const modelSelect = screen.getByRole('combobox', { name: 'Model' })
    const effortSelect = screen.getByRole('combobox', { name: 'Effort' })
    expect(advanced).toContainElement(modelSelect)
    expect(advanced).toContainElement(effortSelect)
    expect(modelSelect).toHaveValue('opus')
    expect(effortSelect).toHaveValue('high')
    expect([...modelSelect.querySelectorAll('option')].map((o) => o.textContent)).toEqual(['Opus', 'Sonnet', 'Custom…'])
    expect([...effortSelect.querySelectorAll('option')].map((o) => o.textContent)).toEqual(['Low', 'High'])

    fireEvent.change(modelSelect, { target: { value: '__custom__' } })
    const customInput = screen.getByRole('textbox', { name: 'Custom model' })
    fireEvent.change(customInput, { target: { value: 'claude-opus-5-5' } })
    expect(pickedModel).toBe('claude-opus-5-5')

    fireEvent.change(effortSelect, { target: { value: 'low' } })
    expect(pickedEffort).toBe('low')
  })

  it('keeps Advanced model and effort visible when headless while hiding permission mode and extra args', () => {
    const codexHeadless = {
      name: 'codex',
      binary: 'codex',
      available: true,
      has_hooks: true,
      headless: true,
      default_mode: 'agent',
      permission_modes: [{ id: 'on-request', label: 'Ask when it wants to', dangerous: false }],
      supports_model: true,
      models: [{ id: 'gpt-5.4', label: 'GPT-5.4' }],
      default_model: 'gpt-5.4',
      effort_levels: [{ id: 'high', label: 'High' }],
      default_effort: 'high',
    } as RuntimeInfo
    render(
      <LaunchOptions
        runtime={codexHeadless}
        headless
        mode={null}
        onMode={() => {}}
        model={null}
        onModel={() => {}}
        effort={null}
        onEffort={() => {}}
        extra=""
        onExtra={() => {}}
      />,
    )
    expect(screen.getByText('Advanced')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Model' })).toHaveValue('gpt-5.4')
    expect(screen.getByRole('combobox', { name: 'Effort' })).toHaveValue('high')
    expect(screen.queryByRole('combobox', { name: 'Permission mode' })).toBeNull()
    expect(screen.queryByText(/Extra arguments/)).toBeNull()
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
