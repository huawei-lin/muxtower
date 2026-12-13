import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { SessionEntry } from '../model/facets'
import { SessionsNav } from './sessions-nav'

const daemon = { id: 'd1', name: 'nas', url: 'http://nas.test', token: 't' } as never
const s = (id: string, over: Partial<Session>): SessionEntry => ({
  key: `d1/${id}`,
  daemon,
  session: {
    id,
    name: id,
    runtime: 'claude-code',
    state: 'idle',
    needs_attention: false,
    updated_at: '2026-11-05T10:00:00Z',
    ...over,
  } as Session,
})
let entries = [
  s('a', { machine: 'nas', cwd: '/home/me/web', source: 'adopted', account: 'me@example.com' }),
  s('b', { machine: 'mac', cwd: '/Users/me/notes', source: 'remote_control', runtime: 'codex', account: 'work@example.com' }),
]
vi.mock('../hooks/use-session-entries', () => ({ useSessionEntries: () => ({ entries, daemons: [], loading: false }) }))

vi.stubGlobal('matchMedia', (query: string) => ({
  matches: false,
  media: query,
  addEventListener: () => {},
  removeEventListener: () => {},
}))

function renderNav() {
  const root = createRootRoute({ component: () => <SessionsNav replace /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
}

it('holds all the filter menu did: everything, devices and folders, agents, sources, accounts', async () => {
  renderNav()
  const nav = await screen.findByRole('navigation', { name: 'Sessions' })
  for (const name of ['All sessions', 'nas', 'mac', 'web', 'notes'])
    expect(within(nav).getByRole('link', { name: new RegExp(name) })).toBeInTheDocument()
  for (const section of ['Devices', 'Agents', 'Sources', 'Accounts']) expect(within(nav).getByText(section)).toBeInTheDocument()
})

it('lists the projects in the owner’s order kept on the hub, the same as the list’s groups, the rest after by name', async () => {
  addDaemon()
  server.use(
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: ['acme/web', 'acme/shop'] })),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/usage`, () => HttpResponse.json([])),
  )
  const was = entries
  entries = ['acme/api', 'acme/shop', 'acme/infra', 'acme/web'].map((project, i) =>
    s(`p${i}`, { machine: 'nas', cwd: `/home/me/p${i}`, project }),
  )
  try {
    renderNav()
    const nav = await screen.findByRole('navigation', { name: 'Sessions' })
    const projects = () =>
      [...within(nav).getByText('Projects').closest('div')!.parentElement!.querySelectorAll('a')].map((a) =>
        a.textContent?.replace(/\d+$/, ''),
      )
    await waitFor(() => expect(projects()).toEqual(['acme/web', 'acme/shop', 'acme/api', 'acme/infra']))
  } finally {
    entries = was
  }
})
