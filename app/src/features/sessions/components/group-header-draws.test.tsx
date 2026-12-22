import { fireEvent, render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { SessionEntry } from '../model/facets'
import { groupEntries } from '../model/query'
import { useListPrefs, useNewSessionRequest } from '../store'
import { SessionList } from './session-list'

vi.mock('./session-list-row', () => ({
  SessionListRow: ({ entry }: { entry: SessionEntry }) => <a href={`#${entry.key}`}>{entry.session.name}</a>,
}))
// A project header's menu is drawn each time its header is.
const drawn = vi.hoisted((): string[] => [])
vi.mock('./project-sort', async (original) => {
  const real = await original<typeof import('./project-sort')>()
  return {
    ...real,
    ProjectMenu: (props: Parameters<typeof real.ProjectMenu>[0]) => {
      drawn.push(props.label)
      return <real.ProjectMenu {...props} />
    },
  }
})

// And a device's folder's icon each time that folder's header is.
const folders = vi.hoisted(() => ({ drawn: 0 }))
vi.mock('./place-icon', async (original) => {
  const real = await original<typeof import('./place-icon')>()
  return {
    ...real,
    PlaceIcon: (props: Parameters<typeof real.PlaceIcon>[0]) => {
      folders.drawn++
      return <real.PlaceIcon {...props} />
    },
  }
})

const daemon = { id: 'd1', name: 'hub', url: DAEMON_URL, token: 't' }
const entry = (id: string, project: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `d1/${id}`,
  daemon,
  session: {
    id, name: id, runtime: 'claude-code', cwd: `/home/me/${project}`, project, project_source: 'set', source: 'launched',
    machine: 'build-box', on_host: true, state: 'idle', needs_attention: false,
    created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-05T10:00:00Z', ...over,
  } as Session, // prettier-ignore
})
const sessions = [entry('api-1', 'acme/api'), entry('shop-1', 'acme/shop'), entry('web-1', 'acme/web')]
const save = vi.fn()

/** As the route draws it: everything given is made anew each time, whatever changed. */
const list = (entries: SessionEntry[], selectedKey: string, stored: string[] = []) => (
  <SessionList
    groups={groupEntries([...entries], 'project', stored)}
    selectedKey={selectedKey}
    foldScope="project"
    context={{}}
    ordering={{ stored, save: (projects) => save(projects) }}
  />
)

beforeEach(() => {
  save.mockClear()
  useListPrefs.setState({ collapsed: [] })
  addDaemon()
  server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })))
})

async function drawnOnce() {
  const view = render(list(sessions, 'd1/api-1'), { wrapper: wrapper() })
  await screen.findByRole('button', { name: 'More for acme/web' })
  await new Promise((r) => setTimeout(r, 50)) // dnd-kit's first measuring, the first answers
  drawn.length = 0
  return view
}

it('another session opened draws no project’s header again', async () => {
  const { rerender } = await drawnOnce()
  rerender(list(sessions, 'd1/shop-1'))
  rerender(list(sessions, 'd1/web-1'))
  expect(drawn).toEqual([])
})

it('a session that changed draws its own project’s header alone, whose + then starts where it is now', async () => {
  const { rerender } = await drawnOnce()
  const moved = entry('shop-1', 'acme/shop', { cwd: '/home/me/elsewhere' })
  rerender(list([sessions[0]!, moved, sessions[2]!], 'd1/api-1'))
  expect([...new Set(drawn)]).toEqual(['acme/shop'])
  fireEvent.click(screen.getByRole('button', { name: 'New session in acme/shop' }))
  expect(useNewSessionRequest.getState().preset).toMatchObject({ cwd: '/home/me/elsewhere', project: 'acme/shop' })
})

it('a header not drawn again still moves its project by the order as it is now', async () => {
  const { rerender } = await drawnOnce()
  // A project of another view joined the kept order; what these headers say is the same.
  rerender(list(sessions, 'd1/api-1', ['acme/api', 'acme/hidden', 'acme/shop', 'acme/web']))
  expect(drawn).toEqual([])
  fireEvent.keyDown(screen.getByRole('button', { name: 'More for acme/web' }), { key: 'Enter' })
  fireEvent.click(within(await screen.findByRole('menu')).getByRole('menuitem', { name: 'Move up' }))
  expect(save).toHaveBeenCalledTimes(1)
  expect(save.mock.calls[0]![0]).toEqual(['acme/api', 'acme/hidden', 'acme/web', 'acme/shop'])
})

it('a device’s folder whose session is another, as many as before, draws its header alone, and offers its + by it', async () => {
  // A cloud session: no computer to start another on, so no "+".
  const cloud = entry('notes-1', 'notes', { source: 'remote_control', on_host: false, machine: null })
  const here = entry('notes-2', 'notes')
  const other = entry('recipes-1', 'recipes')
  const device = (notes: SessionEntry, selectedKey: string) => (
    <SessionList
      groups={[
        {
          key: 'hub',
          label: 'hub',
          implies: { device: true, folder: true },
          entries: [notes, other],
          sections: [
            { key: '~/notes', label: '~/notes', entries: [notes] },
            { key: '~/recipes', label: '~/recipes', entries: [other] },
          ],
        },
      ]}
      selectedKey={selectedKey}
      foldScope="device"
    />
  )
  const { rerender } = render(device(cloud, 'd1/notes-1'), { wrapper: wrapper() })
  await screen.findByRole('button', { name: 'New session in recipes' })
  expect(screen.queryByRole('button', { name: 'New session in notes' })).toBeNull()
  folders.drawn = 0
  rerender(device(cloud, 'd1/recipes-1')) // another session opened
  expect(folders.drawn).toBe(0)
  rerender(device(here, 'd1/recipes-1'))
  expect(folders.drawn).toBe(1)
  fireEvent.click(screen.getByRole('button', { name: 'New session in notes' }))
  expect(useNewSessionRequest.getState().preset).toMatchObject({ daemonId: 'd1', node: null, cwd: '/home/me/notes' })
})
