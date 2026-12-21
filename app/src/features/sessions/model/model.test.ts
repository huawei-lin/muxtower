import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import {
  NO_ENVIRONMENT,
  agentOf,
  agentsDiffer,
  deviceOf,
  folderOf,
  shortFolderNames,
  sourceOf,
  statusOf,
  type SessionEntry,
} from './facets'
import { facetsOf, folderSuggestions } from './counts'
import { filterEntries, groupEntries } from './query'

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon

function entry(id: string, over: Partial<Session> = {}): SessionEntry {
  const session = {
    id,
    name: id,
    runtime: 'claude-code',
    cwd: '/home/me/projects/web',
    source: 'adopted',
    machine: 'hub',
    state: 'idle',
    needs_attention: false,
    updated_at: '2026-10-25T10:00:00Z',
    ...over,
  } as Session
  return { key: `d1/${id}`, daemon, session }
}

describe('facets', () => {
  it('groups active goals with working sessions while the agent is idle', () => {
    const task = entry('goal')
    const session = { ...task.session, goal: 'active' }
    const items = [{ ...task, session }, entry('idle')]
    expect(statusOf(session)).toBe('working')
    expect(facetsOf(items).views.working).toBe(1)
    expect(filterEntries(items, { view: 'working', group: 'status' })).toEqual([items[0]])
    expect(statusOf({ ...session, state: 'error' })).toBe('error')
    expect(statusOf({ ...session, state: 'needs_answer', needs_attention: true })).toBe('needs')
    expect(statusOf({ ...session, offline: true })).toBe('idle')
    expect(statusOf({ ...session, interrupted_at: '2026-12-20T08:00:00Z' })).toBe('idle')
    expect(statusOf({ ...session, archived_at: '2026-12-20T08:00:00Z' })).toBe('idle')
  })

  it.each(['', '  ', 'paused', 'Paused · later', 'Blocked · wait', 'Usage limited · wait', 'Budget limited · wait'])(
    'does not count an inactive goal as working (%s)',
    (goal) => {
      const session = { ...entry('goal').session, goal }
      expect(statusOf(session)).toBe('idle')
      expect(statusOf({ ...session, state: 'busy' })).toBe('working')
    },
  )

  it('needs you as the daemon says: a trigger its agent made waiting, though its agent works on; not once it is decided', () => {
    const asking = entry('watcher', {
      state: 'busy',
      needs_you: true,
      trigger_approvals: [{ id: 't1', name: 'acme-web-releases', instruction: 'Read the notes' }],
    })
    const decided = entry('watcher', { state: 'busy', needs_you: false, trigger_approvals: [] })
    expect(statusOf(entry('old', { needs_attention: true }).session)).toBe('needs') // a daemon from before needs_you
    expect(statusOf(asking.session)).toBe('needs')
    expect(statusOf(decided.session)).toBe('working')
    expect(facetsOf([asking, entry('b')]).views.needs).toBe(1)
    expect(facetsOf([decided, entry('b')]).views.needs).toBe(0)
    expect(filterEntries([entry('b'), asking], { view: 'needs', group: 'status' }).map((e) => e.session.id)).toEqual(['watcher'])
  })

  it('classifies status, folder and source', () => {
    expect(statusOf(entry('a', { needs_attention: true, state: 'needs_permission' }).session)).toBe('needs')
    expect(statusOf(entry('a', { state: 'busy' }).session)).toBe('working')
    expect(folderOf(entry('a').session)).toBe('~/projects/web')
    expect(folderOf(entry('a', { cwd: '/root' }).session)).toBe('~')
    expect(folderOf(entry('a', { cwd: '/srv/app/' }).session)).toBe('/srv/app')
    expect(folderOf(entry('a', { cwd: '' }).session)).toBeNull()
    expect(sourceOf(entry('a', { source: 'remote_control', origin: 'claude_code_cli' }).session)).toBe('CLI')
    expect(sourceOf(entry('a', { source: 'remote_control', origin: 'desktop_app' }).session)).toBe('Desktop app')
    expect(sourceOf(entry('a', { source: 'launched' }).session)).toBe('muxtower')
    // headless as its source says (the hub says so for an older node's headless threads), whatever the source
    const caps = { headless: true } as Session['capabilities']
    expect(sourceOf(entry('a', { source: 'some_server', capabilities: caps } as unknown as Partial<Session>).session)).toBe('Headless')
    expect(sourceOf(entry('a', { source: 'codex', origin: 'codex_app_server', capabilities: caps }).session)).toBe('Headless')
    // a tmux pane that also runs Remote Control is found in tmux
    expect(sourceOf(entry('a', { source: 'adopted', origin: 'claude_code_cli' }).session)).toBe('tmux')
    expect(sourceOf(entry('a', { source: 'remote_control', origin: 'claude_desktop' }).session)).toBe('Desktop app')
    // the process file's entrypoint, as the daemon passes it on
    expect(sourceOf(entry('a', { source: 'remote_control', origin: 'claude_code_sdk_cli' }).session)).toBe('SDK')
    expect(sourceOf(entry('a', { source: 'remote_control', origin: 'claude_code_claude_vscode' }).session)).toBe('IDE')
    // the threads of Codex's shared app-server, by the client that started them
    expect(sourceOf(entry('a', { source: 'codex_shared', origin: 'codex_cli' }).session)).toBe('CLI')
    expect(sourceOf(entry('a', { source: 'codex_shared', origin: 'codex_desktop' }).session)).toBe('Desktop app')
    expect(sourceOf(entry('a', { source: 'codex_shared', origin: 'codex_vscode' }).session)).toBe('IDE')
    expect(sourceOf(entry('a', { source: 'codex', capabilities: caps }).session)).toBe('Headless')
  })

  it('names the device: the daemon machine, else the kind of machine the folder is on', () => {
    expect(deviceOf(entry('a').session)).toBe('hub')
    expect(deviceOf(entry('a', { machine: null, cwd: '/Users/me/jobs' }).session)).toBe('Mac')
    expect(deviceOf(entry('a', { machine: null, cwd: '/home/me' }).session)).toBe('Linux')
    expect(deviceOf(entry('a', { machine: null, cwd: '' }).session)).toBeNull()
  })

  it('shortens folders as far as they stay apart', () => {
    const names = shortFolderNames(['~/projects', '~/projects/web/app', '~/work/app', '~'])
    expect([...names.values()]).toEqual(['projects', 'web/app', 'work/app', '~'])
  })
})

describe('query', () => {
  const entries = [
    entry('idle-old', { updated_at: '2026-10-25T08:00:00Z' }),
    entry('idle-new', { updated_at: '2026-10-25T09:00:00Z', cwd: '/home/me/projects/api' }),
    entry('waiting-late', { needs_attention: true, state: 'needs_answer', updated_at: '2026-10-25T09:30:00Z' }),
    entry('waiting-early', { needs_attention: true, state: 'needs_permission', updated_at: '2026-10-25T09:00:00Z' }),
    entry('busy', { state: 'busy' }),
    entry('away', { source: 'remote_control', machine: null, cwd: '' }),
    entry('helper', { role: 'concierge' }),
  ]

  it('groups by status: the assistant pinned, what needs you first and longest waiting first', () => {
    const groups = groupEntries(entries, 'status')
    expect(groups.map((g) => g.label)).toEqual(['Concierge', 'Needs you', 'Working', 'Idle'])
    expect(groups[1].entries.map((e) => e.session.id)).toEqual(['waiting-early', 'waiting-late'])
    expect(groups[3].entries.map((e) => e.session.id)).toEqual(['away', 'idle-new', 'idle-old'])
  })

  it('groups by device, then folder (most sessions first), with the unknown ones last', () => {
    const groups = groupEntries(entries, 'device')
    expect(groups.map((g) => g.label)).toEqual(['Concierge', 'hub', NO_ENVIRONMENT])
    expect(groups[1].sections!.map((s) => [s.label, s.entries.length])).toEqual([
      ['~/projects/web', 4],
      ['~/projects/api', 1],
    ])
    expect(groups[2].sections).toBeUndefined() // only an unknown folder: no second level
    expect(groups[1].entries.map((e) => e.session.id)).toEqual(['waiting-early', 'waiting-late', 'busy', 'idle-old', 'idle-new'])
    expect(groups[1].implies).toEqual({ device: true, folder: true })
  })

  it('lists what the owner pinned above the rest, under the assistant, whatever the grouping', () => {
    const withPins = [
      ...entries,
      entry('kept', { pinned: true, updated_at: '2026-10-25T07:00:00Z' }),
      entry('kept-waiting', { pinned: true, needs_attention: true }),
    ]
    for (const by of ['status', 'device', 'none'] as const) {
      const groups = groupEntries(withPins, by)
      expect(groups.slice(0, 2).map((g) => g.label)).toEqual(['Concierge', 'Pinned'])
      expect(groups[1].entries.map((e) => e.session.id)).toEqual(['kept-waiting', 'kept'])
      expect(
        groups
          .slice(2)
          .flatMap((g) => g.entries)
          .some((e) => e.session.pinned),
      ).toBe(false)
    }
  })

  it('puts finished turns nobody has looked at between what needs you and what works', () => {
    const withNews = [...entries, entry('finished', { unread: true, updated_at: '2026-10-25T09:45:00Z' })]
    expect(statusOf(withNews.at(-1)!.session)).toBe('unread')
    expect(groupEntries(withNews, 'status').map((g) => g.label)).toEqual(['Concierge', 'Needs you', 'Finished, unread', 'Working', 'Idle'])
    // The assistant keeps its place in every view (assistant-place.test.ts); the view's own match is 'finished'.
    expect(filterEntries(withNews, { view: 'unread', group: 'status' }).map((e) => e.session.id)).toEqual(['helper', 'finished'])
    expect(facetsOf(withNews).views.unread).toBe(1)
    // busy wins: it is working on the next turn already
    expect(statusOf(entry('a', { unread: true, state: 'busy' }).session)).toBe('working')
  })

  it('keeps hidden sessions out of every list and count but their own', () => {
    const withHidden = [...entries, entry('tucked', { hidden: true, needs_attention: true, state: 'needs_answer' })]
    const ids = (view: 'all' | 'needs' | 'hidden') => filterEntries(withHidden, { view, group: 'status' }).map((e) => e.session.id)
    expect(ids('all')).not.toContain('tucked')
    expect(ids('needs')).not.toContain('tucked')
    expect(ids('hidden')).toEqual(['tucked'])
    const facets = facetsOf(withHidden)
    expect([facets.views.all, facets.views.needs, facets.views.hidden]).toEqual([6, 2, 1])
  })

  it('keeps archived sessions in their own view, apart from hidden ones', () => {
    const withAside = [...entries, entry('done', { archived_at: '2026-10-25T11:00:00Z' }), entry('tucked', { hidden: true })]
    const ids = (view: 'all' | 'hidden' | 'archived') => filterEntries(withAside, { view, group: 'status' }).map((e) => e.session.id)
    expect(ids('all')).not.toContain('done')
    expect(ids('hidden')).toEqual(['tucked'])
    expect(ids('archived')).toEqual(['done'])
    const facets = facetsOf(withAside)
    expect([facets.views.all, facets.views.hidden, facets.views.archived]).toEqual([6, 1, 1])
  })

  it('lists sessions a restart interrupted only under Interrupted, whatever else they are', () => {
    const cut = entry('cut', { interrupted_at: '2026-11-03T08:00:00Z', hidden: true })
    const ids = (view: 'all' | 'hidden' | 'interrupted') =>
      filterEntries([...entries, cut], { view, group: 'status' }).map((e) => e.session.id)
    expect(ids('all')).not.toContain('cut')
    expect(ids('hidden')).not.toContain('cut')
    expect(ids('interrupted')).toEqual(['cut'])
    expect(facetsOf([...entries, cut]).views.interrupted).toBe(1)
  })

  it('groups by source', () => {
    expect(groupEntries(entries, 'source').map((g) => g.label)).toEqual(['Concierge', 'tmux', 'Remote Control'])
  })

  it('filters by view, device, folder and text', () => {
    // What each narrowing matches; the assistant, kept in every view (assistant-place.test.ts), left out here.
    const ids = (q: Parameters<typeof filterEntries>[1]) =>
      filterEntries(entries, q)
        .map((e) => e.session.id)
        .filter((id) => id !== 'helper')
    expect(ids({ view: 'needs', group: 'status' })).toEqual(['waiting-late', 'waiting-early'])
    expect(ids({ view: 'all', group: 'status', device: NO_ENVIRONMENT })).toEqual(['away'])
    expect(ids({ view: 'all', group: 'status', device: 'hub', folder: '~/projects/api' })).toEqual(['idle-new'])
    expect(ids({ view: 'all', group: 'status', source: 'Remote Control' })).toEqual(['away'])
    expect(ids({ view: 'all', group: 'status', q: 'BUSY' })).toEqual(['busy'])
  })

  it('counts views, devices with their folders, and sources, without the assistant', () => {
    const facets = facetsOf(entries)
    expect(facets.views).toEqual({ all: 6, needs: 2, unread: 0, working: 1, hidden: 0, archived: 0, interrupted: 0 })
    expect(facets.devices.map(({ label, count, needs }) => ({ label, count, needs }))).toEqual([
      { label: 'hub', count: 5, needs: 2 },
      { label: NO_ENVIRONMENT, count: 1, needs: 0 },
    ])
    expect(facets.devices[0].folders).toEqual([
      { label: '~/projects/web', count: 4, needs: 2, kind: 'folder' },
      { label: '~/projects/api', count: 1, needs: 0, kind: 'folder' },
    ])
    expect(facets.devices[1].folders).toEqual([]) // only an unknown folder
    expect(facets.sources.map((s) => s.label)).toEqual(['tmux', 'Remote Control'])
  })
})

describe('accounts', () => {
  const work = entry('w', { account: 'me@work.test' })
  const own = entry('o', { account: 'me@home.test' })
  const key = entry('k', { account: 'API key' })

  it('are a facet, a filter and a grouping only when sessions run as more than one', () => {
    expect(facetsOf([work, entry('x', { account: 'me@work.test' })]).accounts).toEqual([])
    const facets = facetsOf([work, own, key, entry('u')])
    expect(facets.accounts.map((a) => a.label)).toEqual(['API key', 'me@home.test', 'me@work.test', 'Unknown account'])
    expect(filterEntries([work, own, key], { view: 'all', group: 'status', account: 'me@work.test' })).toEqual([work])
    const groups = groupEntries([work, own, entry('w2', { account: 'me@work.test' })], 'account')
    expect(groups.map((g) => [g.label, g.entries.length, g.implies.account])).toEqual([
      ['me@work.test', 2, true],
      ['me@home.test', 1, true],
    ])
  })
})

describe('agents', () => {
  const claude = entry('c', { runtime_label: 'Claude Code', runtime_icon: 'star' })
  const codex = entry('x', { runtime: 'codex', runtime_label: 'Codex', source: 'launched' })
  const shared = entry('s', { runtime: 'codex', runtime_label: 'Codex', runtime_icon: 'hex', source: 'codex_shared', origin: 'codex_cli' })
  const own = entry('o', { runtime: 'aider' })

  it("are named as their runtime labels them; without a label (an older daemon) by the runtime's name", () => {
    expect([claude, codex, own].map((e) => agentOf(e.session))).toEqual(['Claude Code', 'Codex', 'aider'])
  })

  it("carry their runtime's mark, from any of their sessions that has one, served by its daemon", () => {
    const facets = facetsOf([own, codex, shared, claude])
    expect(facets.agents.map((a) => [a.label, a.mark?.id ?? null])).toEqual([
      ['aider', null],
      ['Claude Code', 'star'],
      ['Codex', 'hex'],
    ])
    expect(facets.agents[1].mark?.daemonId).toBe(claude.daemon.id)
  })

  it('are a facet, a filter and a grouping only when the sessions are more than one agent', () => {
    expect(facetsOf([claude, entry('c2')]).agents).toEqual([])
    expect(agentsDiffer([claude.session, entry('c2').session])).toBe(false)
    expect(agentsDiffer([claude.session, codex.session])).toBe(true)
    // by name, whatever the counts
    const facets = facetsOf([own, codex, shared, claude])
    expect(facets.agents.map((a) => [a.label, a.count])).toEqual([
      ['aider', 1],
      ['Claude Code', 1],
      ['Codex', 2],
    ])
    const ids = (q: Parameters<typeof filterEntries>[1]) => filterEntries([claude, codex, shared], q).map((e) => e.session.id)
    expect(ids({ view: 'all', group: 'status', agent: 'Codex' })).toEqual(['x', 's'])
    expect(ids({ view: 'all', group: 'status', q: 'codex' })).toEqual(['x', 's'])
    const groups = groupEntries([codex, claude, shared], 'agent')
    expect(groups.map((g) => [g.label, g.entries.length, g.implies.agent])).toEqual([
      ['Claude Code', 1, true],
      ['Codex', 2, true],
    ])
  })

  it("tell apart sources that are named alike: a CLI is Claude Code's or Codex's", () => {
    const rc = entry('r', { source: 'remote_control', origin: 'claude_code_cli' })
    expect(sourceOf(rc.session)).toBe(sourceOf(shared.session))
    expect(agentOf(rc.session)).not.toBe(agentOf(shared.session))
  })
})

describe('new session folders', () => {
  it('come from where a new session would start: this daemon, or one of its nodes', () => {
    const here = entry('h', { on_host: true, cwd: '/home/me/projects/web' })
    const elsewhere = entry('e', { on_host: false, cwd: '/home/me/projects/other' })
    const mac = entry('m', { on_host: true, node: 'mac', cwd: '/Users/me/code/app' })
    expect(folderSuggestions([here, elsewhere, mac], 'd1', null, '/home/me').map((f) => f.label)).toEqual(['~/projects/web'])
    expect(folderSuggestions([here, elsewhere, mac], 'd1', 'mac', '/Users/me').map((f) => f.label)).toEqual(['~/code/app'])
  })
})
