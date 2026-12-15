import { fireEvent, render, screen, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import type { MachineSettings, SettingView } from '@/lib/api/types'
import { APP_LAYOUT } from '../model/app-layout'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { MachinePage } from './machine-page'

const m = vi.hoisted(() => ({ remove: vi.fn(), change: vi.fn(), navigate: vi.fn(), settings: undefined as unknown }))
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => m.navigate,
  Link: ({ params, search, children, ...props }: { params?: object; search?: object; children?: ReactNode }) => (
    <a href={JSON.stringify({ params, search })} {...props}>
      {children}
    </a>
  ),
}))
vi.mock('@/features/daemons/api/use-daemon-me', () => ({
  useDaemonMe: (id: string) => ({
    isPending: false,
    data: { daemon_name: id === 'h2' ? 'box2' : 'nas', version: '0.1.67', default_folder: '/home/me' },
  }),
}))
vi.mock('@/lib/daemons/use-nodes', () => ({
  useNodes: () => ({
    isPending: false,
    data: [
      { name: 'mac', online: true, version: '0.1.66', update: '0.1.67', default_folder: '/Users/me/work', last_seen: null },
      { name: 'old', online: false, version: '0.1.60', update: null, last_seen: '2026-11-01T10:00:00Z' },
      { name: 'lab', label: 'Studio', online: true, version: '0.1.67', update: null, last_seen: null },
    ],
  }),
}))
vi.mock('@/features/daemons/api/use-nodes', () => ({
  useRemoveNode: () => ({ mutate: m.remove, isPending: false }),
  useLabelMachine: () => ({ mutate: vi.fn(), isPending: false, error: null }),
}))
vi.mock('@/features/daemons/components/account-settings', () => ({ AccountSettings: () => null }))
vi.mock('@/features/daemons/components/node-address', () => ({ NodeAddress: () => null }))
vi.mock('@/features/daemons/components/hub-update', () => ({ HubUpdate: () => null }))
vi.mock('@/features/palette/components/search-status', () => ({ SearchStatus: () => null }))
vi.mock('@/features/voice/components/tts-settings', () => ({ TtsSettings: () => null }))
vi.mock('../api/use-settings', () => ({
  useMachineSettings: () => ({ data: m.settings, error: null }),
  useChangeSettings: () => ({ mutate: m.change, isPending: false, error: null }),
}))

const view = (key: string, over: Partial<SettingView>) =>
  ({ key, label: key, help: '', section: 'New sessions', group: '', kind: 'choice', applies: 'now', value: null, default: null,
    source: 'default', pending: false, choices: [], hub_only: false, more: false, hidden: false, switch_off: null, switch_on: null, ...over,
  }) as SettingView // prettier-ignore

beforeEach(() => {
  useDaemonsStore.setState({
    daemons: [
      { id: 'h1', name: 'nas', url: 'https://nas.example', token: 't' } as Daemon,
      { id: 'h2', name: 'box2', url: 'https://box2.example', token: 't' } as Daemon,
    ],
  })
  m.remove.mockClear()
  m.change.mockClear()
  m.settings = { machine: 'mac', settings: [] } satisfies MachineSettings
})

it('the hub: online, its version and folder; never removable', () => {
  render(<MachinePage daemonId="h1" machine="nas" />, { wrapper: wrapper() })
  const about = screen.getByRole('region', { name: 'About' })
  expect(about.textContent).toContain('hub')
  expect(about.textContent).toContain('v0.1.67')
  expect(about.textContent).toContain('/home/me')
  expect(screen.queryByRole('button', { name: /Remove/ })).toBeNull()
})

it('a node: its folder and its update; removed only after a confirm that can be cancelled', () => {
  render(<MachinePage daemonId="h1" machine="mac" />)
  expect(screen.getByRole('region', { name: 'About' }).textContent).toContain('/Users/me/work')
  expect(screen.getByText(/pipx install --force muxtower==0\.1\.67/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Remove mac…' }))
  fireEvent.click(within(screen.getByRole('alertdialog', { name: 'Remove mac?' })).getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(m.remove).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Remove mac…' }))
  fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Remove mac' }))
  expect(m.remove).toHaveBeenCalledWith('mac', expect.anything())
})

it('an offline node: since when, and nothing to set', () => {
  m.settings = { machine: 'old', settings: [view('recovery.mode', { choices: ['ask', 'off'], value: 'ask' })] }
  render(<MachinePage daemonId="h1" machine="old" />)
  expect(screen.getByRole('region', { name: 'About' }).textContent).toContain('offline since')
  expect(screen.queryByRole('radio')).toBeNull()
})

it("an older node's settings (no layout, its old keys): shown by section and sent as they are; hub-only ones not", () => {
  m.settings = {
    machine: 'mac',
    settings: [
      view('launch.codex_mode', { label: 'Codex permission mode', choices: ['agent', 'untrusted'], value: 'agent' }),
      view('notify.agent_started', { label: 'Hub only', choices: ['needs', 'off'], value: 'needs', hub_only: true }),
    ],
  }
  render(<MachinePage daemonId="h1" machine="mac" />)
  expect(screen.getByRole('region', { name: /New sessions/ })).toBeInTheDocument()
  expect(screen.queryByText('Hub only')).toBeNull()
  fireEvent.click(screen.getByRole('radio', { name: 'untrusted' }))
  expect(m.change).toHaveBeenCalledWith({ 'launch.codex_mode': 'untrusted' })
})

it('a daemon this device is not paired with: said, not loaded for ever', () => {
  render(<MachinePage daemonId="gone" machine="nas" />)
  expect(screen.getByText(/Unknown daemon/)).toBeInTheDocument()
})

it("a second hub's page: all its settings, the hub's own too, and its sub-pages opened for it", () => {
  m.settings = {
    machine: 'box2',
    layout: APP_LAYOUT,
    settings: [
      view('notify.agent_started', {
        label: 'Sessions started by an agent',
        group: 'notifications.agent_started',
        choices: ['needs', 'off'],
        value: 'needs',
        hub_only: true,
      }),
    ],
  } satisfies MachineSettings
  render(<MachinePage daemonId="h2" machine="box2" />, { wrapper: wrapper() })
  expect(screen.getByRole('region', { name: 'About' }).textContent).toContain('hub')
  fireEvent.click(screen.getByRole('radio', { name: 'off' }))
  expect(m.change).toHaveBeenCalledWith({ 'notify.agent_started': 'off' })
  // Its playbook, dictionary and triggers: of this hub, not the first.
  for (const page of ['Team playbook', 'Dictionary', 'Triggers'])
    expect(JSON.parse(screen.getByRole('link', { name: page }).getAttribute('href')!).search).toEqual({ hub: 'h2' })
})

it('a labelled node: removing it names its label with its name, its key', () => {
  render(<MachinePage daemonId="h1" machine="lab" />)
  fireEvent.click(screen.getByRole('button', { name: 'Remove Studio (lab)…' }))
  expect(screen.getByRole('alertdialog', { name: 'Remove Studio (lab)?' })).toBeInTheDocument()
})
