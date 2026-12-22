import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/api/client'
import type { Daemon } from '@/lib/daemons/types'
import { JoinPanel, MachinesPanel } from './machines'

const join = vi.hoisted(() => ({
  mutate: vi.fn(),
  data: undefined as { code: string; expires_at: string } | undefined,
  error: null as Error | null,
}))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ params, children, ...props }: { params: { daemonId: string; machine: string }; children?: ReactNode }) => (
    <a href={`/settings/machines/${params.daemonId}/${params.machine}`} {...props}>
      {children}
    </a>
  ),
}))
vi.mock('@/features/daemons/api/use-daemon-me', () => ({
  useDaemonMe: () => ({
    data: {
      lan_warnings: [
        'LAN address 192.168.1.20 was not available at start: restart muxtower once the network is up, or run muxtower expose lan if it changed',
      ],
      daemon_name: 'nas',
      version: '0.1.67',
      default_folder: '/home/me',
    },
  }),
}))
vi.mock('@/features/sessions/api/use-sessions', () => ({
  useDaemonSessions: () => ({
    data: [
      { id: 'a', node: null, listing: 'listed' },
      { id: 'b', node: null, listing: 'hidden' },
      { id: 'd', node: null, listing: 'archived' },
      { id: 'c', node: 'mac', listing: 'listed' },
    ],
  }),
}))
vi.mock('@/lib/daemons/use-nodes', () => ({
  useNodes: () => ({
    data: [
      { name: 'mac', online: true, version: '0.1.66', update: '0.1.67', sessions: 28, archived: 204, last_seen: null },
      { name: 'old', online: false, version: '0.1.60', update: null, sessions: 232, last_seen: '2026-11-01T10:00:00Z' },
    ],
  }),
}))
vi.mock('@/features/daemons/api/use-nodes', () => ({
  useJoinCode: () => ({ mutate: join.mutate, isPending: false, data: join.data, error: join.error }),
}))

const hub = { id: 'h1', name: 'nas', url: 'https://hub.example', token: 't' } as Daemon
const row = (name: RegExp) => screen.getByRole('link', { name })

beforeEach(() => {
  join.mutate.mockClear()
  join.data = undefined
})

it('lists the hub and each joined computer, each a row to its page: version, sessions, offline, an update', () => {
  render(<MachinesPanel hubs={[hub]} />)
  expect(screen.getByRole('alert')).toHaveTextContent(
    'LAN address 192.168.1.20 was not available at start: restart muxtower once the network is up, or run muxtower expose lan if it changed',
  )
  expect(row(/^nas: its page/)).toHaveAttribute('href', '/settings/machines/h1/nas')
  expect(row(/^nas: its page/).textContent).toContain('nas · hub')
  expect(row(/^nas: its page/).textContent).toContain('v0.1.67 · 2 sessions · 1 archived') // hidden counted, archived apart
  expect(row(/^mac: its page/).textContent).toContain('v0.1.66 · update available · 28 sessions · 204 archived')
  expect(row(/^old: its page/).textContent).toContain('offline · v0.1.60 · 232 sessions') // an older node sends no `archived`
  expect(row(/^old: its page/).textContent).not.toContain('archived')
})

it('says how to pair where no daemon is paired', () => {
  render(<MachinesPanel hubs={[]} />)
  expect(screen.getByText(/No daemon is paired/)).toBeInTheDocument()
})

it('makes a join code, then shows the command with it and copies it', async () => {
  const { rerender } = render(<JoinPanel hubs={[hub]} />)
  fireEvent.click(screen.getByRole('button', { name: /Make a join code/ }))
  expect(join.mutate).toHaveBeenCalled()
  join.data = { code: 'ABCD-1234', expires_at: '2026-12-14T12:00:00Z' }
  rerender(<JoinPanel hubs={[hub]} />)
  const command = 'muxtower pair --join https://hub.example --code ABCD-1234'
  expect(screen.getByText(command)).toBeInTheDocument()
  const writeText = vi.fn(() => Promise.resolve())
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  fireEvent.click(screen.getByRole('button', { name: 'Copy the command' }))
  expect(writeText).toHaveBeenCalledWith(command)
  await waitFor(() => expect(screen.queryByRole('button', { name: /Make a join code/ })).toBeNull())
})

it('says why there is no join code, and how long to wait where too many were asked for', () => {
  join.data = undefined
  join.error = new ApiError(429, 'too many pairing codes asked for; try again in 1790 s', true, undefined, 1790)
  render(<JoinPanel hubs={[hub]} />)
  expect(screen.getByText('No join code: too many pairing codes asked for; try again in 30 min')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Make a join code/ })).toBeEnabled()
})
