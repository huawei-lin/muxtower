import { shortenHome } from '@/lib/folder-paths'
import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { type SessionEntry } from './facets'
import { facetsOf, folderSuggestions } from './counts'
import { computerOf, presetForDevice, presetForFolder, presetForProject, presetForSession } from './new-here'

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
