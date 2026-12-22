import { beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { facetsOf } from './counts'
import type { SessionEntry } from './facets'
import { filterEntries } from './query'

// Each build of a device's folders makes its rows (`withRepositories`) and nests them (`nestFolders`), once each.
const built = vi.hoisted(() => ({ rows: 0, trees: 0 }))
vi.mock('./folders', async (original) => {
  const real = await original<typeof import('./folders')>()
  return {
    ...real,
    withRepositories: (...args: Parameters<typeof real.withRepositories>) => (built.rows++, real.withRepositories(...args)),
    nestFolders: (...args: Parameters<typeof real.nestFolders>) => (built.trees++, real.nestFolders(...args)),
  }
})
beforeEach(() => void Object.assign(built, { rows: 0, trees: 0 }))

const daemon = { id: 'd1', name: 'nas', url: 'http://nas.test', token: 't' } as Daemon
const sessions = () =>
  ['nas', 'mac', 'cloud'].flatMap((machine) =>
    ['notes', 'notes/drafts', 'recipes', 'projects', 'projects/shop'].flatMap((folder) =>
      [null, '2026-11-05T10:00:00Z'].map((archived_at): SessionEntry => {
        const id = `${machine}/${folder}/${archived_at ? 'archived' : 'listed'}`
        const session = { id, name: id, cwd: `/home/me/${folder}`, machine, state: 'idle', needs_attention: false, updated_at: '2026-11-05T10:00:00Z', archived_at } as Session // prettier-ignore
        return { key: `d1/${id}`, daemon, session }
      }),
    ),
  )
/** As the sidebar does: its counts, then what each row of each device lists. */
const everyRow = (entries: SessionEntry[], view: 'all' | 'archived' = 'all') =>
  facetsOf(entries).devices.flatMap((d) =>
    d.folders.map((f) => filterEntries(entries, { view, group: 'status', device: d.label, folder: f.label }).length),
  )

it('the folders of a list are worked out once per device, however many rows ask, the counts included', () => {
  const entries = sessions()
  expect(everyRow(entries)).toHaveLength(15)
  expect(built).toEqual({ rows: 3, trees: 3 })
  everyRow(entries)
  expect(built).toEqual({ rows: 3, trees: 3 })
})

it('again for another place, and for a new list (a session changed)', () => {
  const entries = sessions()
  everyRow(entries)
  everyRow(entries, 'archived')
  expect(built).toEqual({ rows: 6, trees: 6 })
  everyRow([...entries])
  expect(built).toEqual({ rows: 9, trees: 9 })
})

it('a folder with no row of its own is nested for its device alone, from the same rows', () => {
  const entries = sessions()
  everyRow(entries)
  const listed = filterEntries(entries, { view: 'all', group: 'status', device: 'nas', folder: '~' })
  expect(listed).toHaveLength(5)
  expect(built).toEqual({ rows: 3, trees: 4 })
})
