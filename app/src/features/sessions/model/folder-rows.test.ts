import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { belongingsOf } from './belongs'
import { AUTO_CHIPS, OTHER, projectChips } from './chip-groups'
import { facetsOf } from './counts'
import type { SessionEntry } from './facets'
import { nestFolders } from './folders'
import { rank } from './match'
import { filterEntries, groupEntries, queryTitle } from './query'
import { teamProject } from './team'

const daemon = { id: 'd1', name: 'nas', url: 'http://nas.test', token: 't' } as Daemon
let at = 0
const entry = (id: string, cwd: string | undefined, over: Partial<Session> = {}): SessionEntry => ({
  key: `d1/${id}`,
  daemon,
  session: {
    id, name: id, cwd, machine: 'nas', state: 'idle', needs_attention: false,
    updated_at: new Date(Date.UTC(2026, 10, 5, 10, at++)).toISOString(), ...over,
  } as Session,
}) // prettier-ignore
/** Right in a folder outside git: the hub names it after the folder. */
const plain = (id: string, cwd: string, over: Partial<Session> = {}) =>
  entry(id, cwd, { project: cwd.split('/').pop(), project_source: 'folder', ...over })
/** In a folder outside git, its project set by hand. */
const set = (id: string, cwd: string, project: string, over: Partial<Session> = {}) =>
  entry(id, cwd, { project, project_source: 'set', project_anchor: cwd, ...over })
const repo = (id: string, path: string, project: string | null, worktree = path) =>
  entry(id, worktree, {
    git: { repo: path, worktree, branch: worktree === path ? 'main' : worktree.split('-').pop(), remote: project } as Session['git'],
    ...(project ? { project, project_source: 'git remote' as const, project_anchor: path } : {}),
  })
const H = '/home/me'

const CASES: Record<string, SessionEntry[]> = {
  'a plain folder, a project set in a folder below it, and a sibling': [
    plain('n1', `${H}/notes`),
    plain('n2', `${H}/notes`),
    set('g1', `${H}/notes/garden`, 'garden'),
    plain('r1', `${H}/recipes`),
  ],
  'a folder of repositories with sessions right in it': [
    plain('p1', `${H}/projects`),
    repo('s1', `${H}/projects/shop`, 'acme/shop'),
    repo('s2', `${H}/projects/shop`, 'acme/shop'),
    repo('b1', `${H}/projects/blog`, null),
    set('rel', `${H}/projects`, 'release'), // a project that sits at the folder itself
    entry('pm', `${H}/projects`, { project: 'acme/shop', project_source: 'git remote', project_anchor: `${H}/projects/shop` }),
  ],
  'plain folders in a plain folder': [plain('n1', `${H}/notes`), plain('d1', `${H}/notes/drafts`), plain('d2', `${H}/notes/drafts/old`)],
  'worktrees, of a repository whose main folder has no session too': [
    plain('p1', `${H}/projects`),
    repo('w1', `${H}/projects/shop`, 'acme/shop', `${H}/projects/shop-fix`),
    repo('w2', `${H}/projects/blog`, null, `${H}/projects/blog-new`),
    set('in', `${H}/projects/blog-new/theme`, 'theme'), // in a worktree's folder, listed apart from it
  ],
  'a project whose folder is not known': [
    plain('p1', `${H}/projects`),
    repo('s1', `${H}/projects/shop`, 'acme/shop'),
    entry('old', `${H}/projects/old`, { project: 'acme/old', project_source: 'set' }),
  ],
  'one project in two folders, and without a folder': [
    plain('p1', `${H}/projects`),
    plain('w1', `${H}/work`),
    repo('s1', `${H}/projects/shop`, 'acme/shop'),
    repo('s2', `${H}/work/shop`, 'acme/shop'), // a second clone: the project has one row
    entry('s3', undefined, { project: 'acme/shop', project_source: 'set' }),
  ],
  'home and /': [
    plain('h1', H),
    plain('root', '/'),
    plain('e1', '/etc'),
    plain('n1', `${H}/notes`),
    set('g1', `${H}/notes/garden`, 'garden'),
  ],
  'no folder known': [entry('cloud', undefined), plain('n1', `${H}/notes`)],
}
const ids = (list: SessionEntry[]) => list.map((e) => e.session.id).sort()
const rowsOf = (entries: SessionEntry[]) => nestFolders(facetsOf(entries).devices[0].folders)
const rowOf = (entries: SessionEntry[], label: string) => rowsOf(entries).find((n) => n.item.label === label)!
const listed = (entries: SessionEntry[], folder: string) => filterEntries(entries, { view: 'all', group: 'status', device: 'nas', folder })
const groups = (entries: SessionEntry[]) =>
  Object.fromEntries(groupEntries(entries, 'project').map((g) => [`${g.kind ?? 'other'} ${g.label}`, ids(g.entries)]))

describe('a folder row of the sidebar', () => {
  it.each(Object.entries(CASES))('says how many it lists: %s', (_, entries) => {
    const rows = rowsOf(entries)
    expect(rows.length).toBeGreaterThan(1)
    expect(rows.map((n) => [n.item.label, n.total])).toEqual(rows.map((n) => [n.item.label, listed(entries, n.item.label).length]))
    const top = rows.filter((n) => n.depth === 0).reduce((n, r) => n + r.total, 0)
    expect(top).toBe(entries.length) // each session under one top row
  })

  it('counts its own sessions, what is below it nested, with no row between', () => {
    const entries = CASES['a folder of repositories with sessions right in it']
    expect(rowOf(entries, '~/projects')).toMatchObject({ total: 6, item: { count: 1 } })
    const under = rowsOf(entries).filter((n) => n.parent === '~/projects')
    expect(under.map((n) => [n.name, n.total])).toEqual([['acme/shop', 3], ['blog', 1], ['release', 1]]) // prettier-ignore
  })

  it('home and / count theirs too, though they are no project of the list', () => {
    const entries = CASES['home and /']
    expect(rowOf(entries, '~')).toMatchObject({ total: 3, item: { count: 1 } })
    expect(rowOf(entries, '/')).toMatchObject({ total: 2, item: { count: 1 } })
    expect(groups(entries)['other Other']).toEqual(['h1', 'root'])
  })

  it('is told by its own machine and by what the view shows, not by a worktree of the same folder elsewhere', () => {
    const elsewhere = { machine: 'mac' }
    const entries = [
      ...CASES['a plain folder, a project set in a folder below it, and a sibling'],
      entry('wt', `${H}/notes`, {
        ...elsewhere,
        git: { repo: `${H}/main`, worktree: `${H}/notes`, branch: 'x', remote: null } as Session['git'],
      }),
      set('gone', `${H}/notes/garden`, 'garden', { archived_at: '2026-11-05T10:00:00Z' }),
    ]
    expect(ids(listed(entries, '~/notes'))).toEqual(['g1', 'n1', 'n2'])
    const archived = filterEntries(entries, { view: 'archived', group: 'status', device: 'nas', folder: '~/notes' })
    expect(ids(archived)).toEqual(['gone']) // no archived session right in it
  })

  it('an old link to a folder’s direct sessions lists them, by a title that says so', () => {
    const entries = CASES['a folder of repositories with sessions right in it']
    expect(ids(listed(entries, '~/projects/:other'))).toEqual(['p1'])
    expect(ids(listed(CASES['plain folders in a plain folder'], '~/notes/:other'))).toEqual(['n1']) // nothing makes it one but the folder
    expect(queryTitle({ view: 'all', group: 'status', folder: '~/projects/:other', device: 'nas' })).toEqual({
      title: 'Directly in ~/projects',
      short: 'Directly in projects',
      within: 'nas',
    })
    expect(queryTitle({ view: 'all', group: 'status', folder: '~/projects' })).toMatchObject({ title: '~/projects', short: 'projects' })
  })
})

describe('a folder keeps its group when it also holds projects', () => {
  const [n1, n2, garden, recipes] = CASES['a plain folder, a project set in a folder below it, and a sibling']

  it('the sessions right in it stay when a project appears below it, wherever it comes in the list', () => {
    const before = [n1, n2, recipes]
    expect(groups(before)).toEqual({ 'folder notes': ['n1', 'n2'], 'folder recipes': ['r1'] })
    for (const after of [
      [...before, garden],
      [garden, ...before],
    ])
      expect(groups(after)).toEqual({ 'folder notes': ['n1', 'n2'], 'folder recipes': ['r1'], 'project garden': ['g1'] })
    for (const e of before) expect(belongingsOf([...before, garden])(e)).toEqual(belongingsOf([e])(e))
  })

  it('a folder of repositories too, also where one machine only has it so', () => {
    const entries = CASES['a folder of repositories with sessions right in it']
    expect(groups(entries)).toEqual({
      'folder projects': ['p1'],
      'project acme/shop': ['pm', 's1', 's2'],
      'project blog': ['b1'],
      'project release': ['rel'],
    })
    const mac = plain('m1', '/Users/me/projects', { machine: 'mac' })
    expect(groups([...entries, mac])['folder projects']).toEqual(['m1', 'p1'])
  })

  it('search finds them by the folder, no longer by Other', () => {
    const entries = CASES['a folder of repositories with sessions right in it']
    expect(ids(rank(entries, 'project:projects'))).toEqual(['p1'])
    expect(ids(rank(entries, 'project:other'))).toEqual([])
  })

  it('its chip is the folder’s, with the folder’s team; in a full row the last ones give way', () => {
    const entries = CASES['a folder of repositories with sessions right in it']
    expect(projectChips([], entries)!.map((c) => c.label)).toContain('projects')
    expect(teamProject(entries, 'projects')).toBe('projects')
    const cloud = entry('cloud', undefined)
    const five = ['a', 'b', 'c', 'd', 'e'].map((n) => repo(n, `${H}/projects/${n}`, `acme/${n}`))
    const chips = (list: SessionEntry[]) => projectChips([], list)!.map((c) => c.projects[0])
    expect(chips([...five, cloud]).at(-1)).toBe(OTHER)
    const full = chips([...five, cloud, plain('p1', `${H}/projects`)])
    expect(full).toHaveLength(AUTO_CHIPS)
    expect(full).toContain('projects')
    expect(full).not.toContain(OTHER)
  })
})
