import { shortenHome } from '@/lib/folder-paths'
import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { OTHER } from './belongs'
import { NO_ENVIRONMENT, UNKNOWN_ACCOUNT, UNKNOWN_FOLDER, type SessionEntry } from './facets'
import { looseIn } from './workspaces'
import { facetsOf, folderSuggestions } from './counts'
import {
  computerOf,
  matchesPresetFolder,
  presetForDevice,
  presetForFolder,
  presetForProject,
  presetForQuery,
  presetForSession,
} from './new-here'
import type { SessionQuery } from './query'

const daemon = { id: 'd1', name: 'nas' } as never
const NODES = ['mac']
/** Sessions as the hub lists them: its own terminals, a node's, Remote Control on either, a cloud one. */
const hub = (over: Partial<Session> = {}) =>
  ({ id: 'abc', name: 's', source: 'launched', machine: 'nas', on_host: true, node: null, cwd: '/home/me/code/shop', ...over }) as Session
const nodeTmux = (over: Partial<Session> = {}) => hub({ id: 'mac~def', machine: 'mac', node: 'mac', cwd: '/Users/me/code/app', ...over })
const rcOnMac = (over: Partial<Session> = {}) =>
  hub({ id: 'cse_01MAC', source: 'remote_control', machine: 'mac', on_host: false, cwd: '/Users/me/code/app', ...over })
const rcOnHub = () => hub({ id: 'cse_01NAS', source: 'remote_control', on_host: true })
const cloud = () => hub({ id: 'cse_01CLOUD', source: 'remote_control', machine: null, on_host: false, cwd: '/workspace' })
const entry = (s: Session): SessionEntry => ({ key: `d1/${s.id}`, daemon, session: s }) as SessionEntry

describe('the computer a new session starts on', () => {
  it('is where the list groups the session: the hub, a node, or nowhere', () => {
    expect(computerOf(hub(), NODES)).toBeNull()
    expect(computerOf(nodeTmux(), NODES)).toBe('mac')
    expect(computerOf(rcOnMac(), NODES)).toBe('mac') // no `~` in its id, still on the Mac
    expect(computerOf(rcOnHub(), NODES)).toBeNull()
    expect(computerOf(cloud(), NODES)).toBeUndefined()
    expect(computerOf(rcOnMac(), [])).toBeUndefined() // the Mac not connected: not the hub instead
  })
})

describe('presets for a new session', () => {
  it('a Mac folder holding only Remote Control sessions: on the Mac, in that folder', () => {
    expect(presetForFolder([entry(rcOnMac())], NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '/Users/me/code/app' })
  })
  it('a mixed folder (a cloud session first): the first that can start, on its computer', () => {
    expect(presetForFolder([entry(cloud()), entry(nodeTmux())], NODES)).toMatchObject({ node: 'mac' })
    expect(presetForFolder([entry(cloud())], NODES)).toBeNull()
  })
  it('a hub folder: the hub; its repository, or a worktree path given', () => {
    const s = hub({ cwd: '/code/shop/api', git: { repo: '/code/shop', worktree: '/code/shop' } as Session['git'] })
    expect(presetForFolder([entry(s)], NODES)).toEqual({ daemonId: 'd1', node: null, cwd: '/code/shop' })
    expect(presetForFolder([entry(s)], NODES, '/w/feature')?.cwd).toBe('/w/feature')
  })
  it('a node session and a device: its node, the default folder for a device', () => {
    expect(presetForSession('d1', nodeTmux(), NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '/Users/me/code/app' })
    expect(presetForDevice([entry(rcOnMac())], NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '' })
  })
  it('"New session here" on a Remote Control session on the Mac: the Mac, its folder, its team', () => {
    expect(presetForSession('d1', rcOnMac({ project: 'acme/app', project_auto: false }), NODES)).toEqual({
      daemonId: 'd1',
      node: 'mac',
      cwd: '/Users/me/code/app',
      project: 'acme/app',
      setProject: true,
    })
    expect(presetForSession('d1', cloud(), NODES)).toBeNull()
  })
  it("takes the session's project, set or from git, but never a folder's name", () => {
    expect(presetForSession('d1', hub({ project: 'acme/shop', project_source: 'git remote' }), NODES)?.project).toBe('acme/shop')
    expect(presetForSession('d1', hub({ project: 'Shop', project_source: 'set' }), NODES)?.project).toBe('Shop')
    expect(presetForSession('d1', hub({ project: 'shop', project_source: 'folder' }), NODES)).not.toHaveProperty('project')
  })
  it('sets the new session to a project only where it was set; one worked out, it works out itself', () => {
    const fromGit = hub({ project: 'acme/shop', project_source: 'git remote', project_auto: true })
    expect(presetForSession('d1', fromGit, NODES)).toMatchObject({ project: 'acme/shop' })
    expect(presetForSession('d1', fromGit, NODES)).not.toHaveProperty('setProject')
    const folder = hub({ project: 'notes', project_source: 'folder', project_auto: true })
    expect(presetForSession('d1', folder, NODES)).not.toHaveProperty('setProject')
    const set = hub({ project: 'Launch', project_source: 'set', project_auto: false })
    expect(presetForSession('d1', set, NODES)).toMatchObject({ project: 'Launch', setProject: true })
    // A project's group: set when one of its sessions has it set, else each works out its own.
    const auto = [entry(hub({ id: 'a', project: 'acme/shop', project_source: 'git remote', project_auto: true }))]
    expect(presetForProject(auto, NODES, 'acme/shop')).toMatchObject({ project: 'acme/shop' })
    expect(presetForProject(auto, NODES, 'acme/shop')).not.toHaveProperty('setProject')
    const mixed = [...auto, entry(hub({ id: 'b', project: 'acme/shop', project_source: 'set', project_auto: false }))]
    expect(presetForProject(mixed, NODES, 'acme/shop')).toMatchObject({ project: 'acme/shop', setProject: true })
  })
  it('in a git worktree: the worktree, not the main folder', () => {
    const s = hub({ cwd: '/w/feature/src', git: { repo: '/code/shop', worktree: '/w/feature' } as Session['git'] })
    expect(presetForSession('d1', s, NODES)?.cwd).toBe('/w/feature')
  })
  it('where its agent works now, inside where it started: that first, then the start; equal: just the one', () => {
    const deeper = nodeTmux({ cwd: '/Users/me/workspace', working_dir: '/Users/me/workspace/launch-plan' })
    expect(presetForSession('d1', deeper, NODES)).toEqual({
      daemonId: 'd1',
      node: 'mac',
      cwd: '/Users/me/workspace/launch-plan',
      places: [
        { label: 'Where it works now', cwd: '/Users/me/workspace/launch-plan' },
        { label: 'Where it started', cwd: '/Users/me/workspace' },
      ],
    })
    const same = nodeTmux({ cwd: '/Users/me/workspace', working_dir: '/Users/me/workspace/' })
    expect(presetForSession('d1', same, NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '/Users/me/workspace' })
    expect(presetForSession('d1', nodeTmux({ working_dir: null }), NODES)).not.toHaveProperty('places')
  })
})

it('uses the logical project path and combines suggestions for both cwd spellings', () => {
  const root = '/home/dev/projects/shop'
  const git = { repo: root, worktree: root } as Session['git']
  const logical = hub({ cwd: root, git })
  const physical = hub({ id: 'physical', cwd: '/storage/shop', folder_cwd: root, git })
  const entries = [entry(physical), entry(logical)]
  const preset = presetForProject(entries, NODES, 'shop')
  expect(preset?.cwd).toBe(root)
  expect(shortenHome(preset!.cwd, '/home/dev')).toBe('~/projects/shop')
  expect(shortenHome(preset!.cwd, '/home/de')).toBe(root)
  expect(shortenHome(preset!.cwd, null)).toBe(root)
  expect(folderSuggestions(entries, 'd1', null, '/home/dev')).toMatchObject([{ label: '~/projects/shop', count: 2 }])
  expect(folderSuggestions(entries, 'd1', null, null)).toMatchObject([{ label: root, count: 2 }])
  const withoutGit = entries.map((e) => ({ ...e, session: { ...e.session, git: null } }))
  expect(facetsOf(withoutGit).devices[0]?.folders).toMatchObject([{ label: '~/projects/shop', count: 2 }])
  const working = { ...physical, working_dir: '/storage/shop/docs' }
  expect(presetForSession('d1', working, NODES)?.cwd).toBe(`${root}/docs`)
})

describe('presetForQuery (context-aware new session from sidebar & chips)', () => {
  const baseQuery = (over: Partial<SessionQuery> = {}): SessionQuery => ({ view: 'all', group: 'status', ...over })

  it('returns null when no scope narrows the list', () => {
    const entries = [entry(hub({ project: 'acme/shop', project_source: 'git remote' }))]
    expect(presetForQuery(entries, NODES, baseQuery())).toBeNull()
    expect(presetForQuery(entries, NODES, baseQuery({ view: 'needs' }))).toBeNull()
    expect(presetForQuery(entries, NODES, baseQuery({ view: 'archived' }))).toBeNull()
  })

  it('prefills project computer, repo folder, and team project when a sidebar project is selected', () => {
    const assistant = hub({ id: 'concierge', role: 'concierge', cwd: '/home/me/assistant', project: null })
    const olderHub = hub({
      id: 'h1',
      project: 'acme/shop',
      project_source: 'set',
      cwd: '/home/me/code/shop',
      git: { repo: '/home/me/code/shop', worktree: '/home/me/code/shop' } as Session['git'],
      updated_at: '2026-01-01T00:00:00Z',
    })
    const newerMac = nodeTmux({
      id: 'mac~m1',
      project: 'acme/shop',
      project_source: 'set',
      cwd: '/Users/me/code/shop',
      git: { repo: '/Users/me/code/shop', worktree: '/Users/me/code/shop' } as Session['git'],
      updated_at: '2026-01-02T00:00:00Z',
    })
    const result = presetForQuery([entry(assistant), entry(olderHub), entry(newerMac)], NODES, baseQuery({ project: 'acme/shop' }))
    expect(result).toEqual({
      preset: { daemonId: 'd1', node: 'mac', cwd: '/Users/me/code/shop', project: 'acme/shop' },
      label: 'New session in acme/shop',
    })
  })

  it('falls back to archived sessions when a selected project has no listed sessions', () => {
    const archived = hub({
      id: 'old',
      project: 'acme/shop',
      project_source: 'set',
      archived_at: '2026-01-01T00:00:00Z',
      cwd: '/home/me/code/shop',
    })
    expect(presetForQuery([entry(archived)], NODES, baseQuery({ project: 'acme/shop' }))).toEqual({
      preset: { daemonId: 'd1', node: null, cwd: '/home/me/code/shop', project: 'acme/shop' },
      label: 'New session in acme/shop',
    })
  })

  it('prefills single-project chips and skips multi-project, Other, role, and session-pinned chips', () => {
    const projectEntry = entry(hub({ project: 'acme/shop', project_source: 'set', cwd: '/home/me/code/shop' }))
    const folderEntry = entry(hub({ id: 'f1', project: null, cwd: '/home/me/notes' }))
    expect(presetForQuery([projectEntry, folderEntry], NODES, baseQuery({ chip: { projects: ['acme/shop'], sessions: [] } }))).toEqual({
      preset: { daemonId: 'd1', node: null, cwd: '/home/me/code/shop', project: 'acme/shop' },
      label: 'New session in acme/shop',
    })
    expect(presetForQuery([projectEntry, folderEntry], NODES, baseQuery({ chip: { projects: ['notes'], sessions: [] } }))).toEqual({
      preset: { daemonId: 'd1', node: null, cwd: '/home/me/notes' },
      label: 'New session in notes',
    })
    expect(
      presetForQuery([projectEntry, folderEntry], NODES, baseQuery({ chip: { projects: ['acme/shop', 'notes'], sessions: [] } })),
    ).toBeNull()
    expect(presetForQuery([projectEntry], NODES, baseQuery({ chip: { projects: [OTHER], sessions: [] } }))).toBeNull()
    expect(presetForQuery([projectEntry], NODES, baseQuery({ chip: { projects: ['acme/shop'], sessions: ['abc'] } }))).toBeNull()
    expect(presetForQuery([projectEntry], NODES, baseQuery({ chip: { projects: ['acme/shop'], sessions: [], roles: ['pm'] } }))).toBeNull()
  })

  it('prefills device, folder, worktree, and workspace scopes from the sidebar', () => {
    const wt = hub({
      id: 'w1',
      cwd: '/home/me/worktrees/feat/src',
      git: { repo: '/home/me/code/shop', worktree: '/home/me/worktrees/feat', branch: 'feat' } as Session['git'],
    })
    const wsChild = nodeTmux({
      id: 'mac~c1',
      cwd: '/Users/me/workspace/app',
      git: { repo: '/Users/me/workspace/app', worktree: '/Users/me/workspace/app' } as Session['git'],
    })
    const wsLoose = nodeTmux({ id: 'mac~l1', cwd: '/Users/me/workspace', git: null })
    const entries = [entry(wt), entry(wsChild), entry(wsLoose)]

    expect(presetForQuery(entries, NODES, baseQuery({ device: 'nas', folder: '~/worktrees/feat' }))).toEqual({
      preset: { daemonId: 'd1', node: null, cwd: '/home/me/worktrees/feat' },
      label: 'New session in feat',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ device: 'mac', folder: '~/workspace' }))).toEqual({
      preset: { daemonId: 'd1', node: 'mac', cwd: '/Users/me/workspace' },
      label: 'New session in workspace',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ device: 'mac', folder: looseIn('~/workspace') }))).toEqual({
      preset: { daemonId: 'd1', node: 'mac', cwd: '/Users/me/workspace' },
      label: 'New session in workspace',
    })
    expect(presetForQuery([entry(wsChild)], NODES, baseQuery({ device: 'mac', folder: '~/workspace/app' }))).toEqual({
      preset: { daemonId: 'd1', node: 'mac', cwd: '/Users/me/workspace/app' },
      label: 'New session in app',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ device: 'mac', folder: UNKNOWN_FOLDER }))).toEqual({
      preset: { daemonId: 'd1', node: 'mac', cwd: '' },
      label: 'New session in mac',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ device: NO_ENVIRONMENT }))).toBeNull()
  })

  it('prefills agent runtime for all supported and custom agents', () => {
    const entries = [
      entry(hub({ id: 's1', runtime: 'claude-code', runtime_label: 'Claude Code' })),
      entry(hub({ id: 's2', runtime: 'codex', runtime_label: 'Codex' })),
      entry(hub({ id: 's3', runtime: 'antigravity', runtime_label: 'Antigravity' })),
      entry(hub({ id: 's4', runtime: 'opencode', runtime_label: 'OpenCode' })),
      entry(hub({ id: 's5', runtime: 'my-agent' })),
    ]
    expect(presetForQuery(entries, NODES, baseQuery({ agent: 'Claude Code' }))).toEqual({
      preset: { daemonId: '', node: null, cwd: '', runtime: 'claude-code' },
      label: 'New Claude Code session',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ agent: 'Codex' }))).toEqual({
      preset: { daemonId: '', node: null, cwd: '', runtime: 'codex' },
      label: 'New Codex session',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ agent: 'Antigravity' }))).toEqual({
      preset: { daemonId: '', node: null, cwd: '', runtime: 'antigravity' },
      label: 'New Antigravity session',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ agent: 'OpenCode' }))).toEqual({
      preset: { daemonId: '', node: null, cwd: '', runtime: 'opencode' },
      label: 'New OpenCode session',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ agent: 'my-agent' }))).toEqual({
      preset: { daemonId: '', node: null, cwd: '', runtime: 'my-agent' },
      label: 'New my-agent session',
    })
  })

  it('prefills account (with inferred machine and runtime) and Headless source', () => {
    const entries = [
      entry(
        nodeTmux({
          id: 'mac~a1',
          runtime: 'codex',
          account: 'Work',
          source: 'codex',
          capabilities: { headless: true } as Session['capabilities'],
        }),
      ),
      entry(hub({ id: 'h1', runtime: 'claude-code', account: 'Personal', source: 'launched' })),
    ]
    expect(presetForQuery(entries, NODES, baseQuery({ account: 'Work' }))).toEqual({
      preset: { daemonId: 'd1', node: 'mac', cwd: '', runtime: 'codex', account: 'Work' },
      label: 'New session (Work)',
    })
    expect(presetForQuery(entries, NODES, baseQuery({ account: UNKNOWN_ACCOUNT }))).toBeNull()
    expect(presetForQuery(entries, NODES, baseQuery({ source: 'Headless' }))).toEqual({
      preset: { daemonId: '', node: null, cwd: '', runtime: 'codex', headless: true },
      label: 'New headless session',
    })
  })
})

describe('matchesPresetFolder', () => {
  const preset = { daemonId: 'd1', node: null, cwd: '/home/me/code/shop', project: 'acme/shop' }
  it('matches exact, home-shortened, cross-machine ~, and subdirectory paths', () => {
    expect(matchesPresetFolder('/home/me/code/shop', '/home/me', preset)).toBe(true)
    expect(matchesPresetFolder('/home/me/code/shop/', '/home/me', preset)).toBe(true)
    expect(matchesPresetFolder('~/code/shop', '/home/me', preset)).toBe(true)
    expect(matchesPresetFolder('~/code/shop', '/Users/me', preset)).toBe(true)
    expect(matchesPresetFolder('~/code/shop/api', '/home/me', preset)).toBe(true)
  })
  it('rejects sibling prefixes, unrelated folders, and cleared input', () => {
    expect(matchesPresetFolder('~/code/shop-v2', '/home/me', preset)).toBe(false)
    expect(matchesPresetFolder('/home/me/other', '/home/me', preset)).toBe(false)
    expect(matchesPresetFolder('', '/home/me', preset)).toBe(false)
  })
})
