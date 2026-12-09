import type { Session } from '@/lib/api/types'
import { expandHome, folderLabelForPath } from '@/lib/folder-paths'
import { OTHER, belongingsOf } from './belongs'
import { chipProjectOf } from './chip-groups'
import {
  AGENTS,
  NO_ENVIRONMENT,
  UNKNOWN_ACCOUNT,
  UNKNOWN_FOLDER,
  accountOf,
  agentOf,
  deviceOf,
  folderName,
  folderPath,
  isAssistant,
  placeOf,
  projectOf,
  sourceOf,
  workingFolderPath,
  type SessionEntry,
} from './facets'
import { homeOf, worktreeOf } from './places'
import type { SessionQuery } from './query'
import { inWorkspace, isWorkspace, workspaceOfLoose, workspacesOf } from './workspaces'

/** Where a new session starts, given in advance: the daemon, the computer joined to it (null: the
 *  daemon's own), the folder (empty: the machine's default), optional agent/account/headless choices,
 *  and, when it joins one, the team project. */
export interface NewSessionPreset {
  daemonId: string
  node: string | null
  cwd: string
  project?: string
  /** The project was set (by the owner or an agent), so the new session is set to it too. Otherwise it is
   *  left to work out its own (`project_auto`): the same project for one started where its git is, and a
   *  folder outside git stays a folder, never a set project of the folder's name. */
  setProject?: true
  runtime?: string
  account?: string
  headless?: boolean
  /** The folders to pick from when there is more than one (`cwd` is the first): where its agent works now,
   *  then where it started. */
  places?: NewSessionPlace[]
}

export interface ScopedNewSession {
  preset: NewSessionPreset
  /** Tooltip and accessible label for the scoped action (e.g. "New session in acme/shop"). */
  label: string
}

export interface NewSessionPlace {
  label: 'Where it works now' | 'Where it started'
  cwd: string
}

/** The computer a session runs on, as the new-session dialog names it: a node's name, or null for the
 *  daemon's own machine; undefined where no session can be started (a cloud session, a computer without
 *  muxtower). The same place the list groups it under (`deviceOf`): a node's session says its node; one
 *  on the daemon's machine says so (`on_host`), as does a terminal it runs itself; a Remote Control session
 *  elsewhere names the computer its process runs on, started there only when that one is a node. */
export function computerOf(session: Session, nodes: readonly string[]): string | null | undefined {
  if (session.node) return session.node
  if (session.on_host || session.source === 'launched' || session.source === 'adopted') return null
  return session.machine && nodes.includes(session.machine) ? session.machine : undefined
}

/** The folder a session runs in, as a place to start another: its worktree or folder as it is. */
const folderOfSession = (s: Session) => s.git?.worktree ?? folderPath(s)

/** "New session here", on a session: its machine, its folder, and its project (set, or from git), which the
 *  new one joins (set to it only when it was set: `joins`); none for one whose project is only its folder's
 *  name (no project). Null where its
 *  computer cannot start one. Its folder is where its agent works now (`working_dir`, a folder inside the one
 *  it started in), offered with the one it started in; else that one alone. */
export function presetForSession(daemonId: string, session: Session, nodes: readonly string[]): NewSessionPreset | null {
  const node = computerOf(session, nodes)
  if (node === undefined) return null
  const project = projectOf(session)
  const started = folderOfSession(session)
  const now = workingFolderPath(session)?.replace(/\/+$/, '')
  const places: NewSessionPlace[] | null =
    now && now !== started.replace(/\/+$/, '')
      ? [
          { label: 'Where it works now', cwd: now },
          { label: 'Where it started', cwd: started },
        ]
      : null
  return { daemonId, node, cwd: places ? now! : started, ...joins(project, [session]), ...(places ? { places } : {}) }
}

/** The project a new session joins (none: no project), set on it only where one of `members` has it set. */
function joins(project: string | null | undefined, members: Session[]): Pick<NewSessionPreset, 'project' | 'setProject'> {
  if (!project) return {}
  return members.some((s) => s.project === project && !s.project_auto) ? { project, setProject: true } : { project }
}

/** The first of `entries` whose computer can start a session, with that computer. */
function startable(entries: SessionEntry[], nodes: readonly string[]) {
  for (const entry of entries) {
    const node = computerOf(entry.session, nodes)
    if (node !== undefined) return { entry, node }
  }
  return null
}

/** A new session in a listed folder: the machine of the sessions it holds, and the folder they share (a
 *  worktree's path, else the repository's main folder, else the folder itself). */
export function presetForFolder(entries: SessionEntry[], nodes: readonly string[], path?: string): NewSessionPreset | null {
  const found = startable(entries, nodes)
  if (!found) return null
  const s = found.entry.session
  return { daemonId: found.entry.daemon.id, node: found.node, cwd: path ?? s.git?.repo ?? s.project_anchor ?? folderPath(s) }
}

/** A new session on a listed device: its machine, in the machine's default folder. */
export function presetForDevice(entries: SessionEntry[], nodes: readonly string[]): NewSessionPreset | null {
  const found = startable(entries, nodes)
  return found ? { daemonId: found.entry.daemon.id, node: found.node, cwd: '' } : null
}

/** A new session in a project (or a folder, `team` false) of the list (grouped by project, across devices): on the computer most of
 *  its sessions that can start one run on, in its repository's main folder there (else its anchor, else
 *  the folder those sessions share most), in that team when the project is one. */
export function presetForProject(entries: SessionEntry[], nodes: readonly string[], project: string, team = true): NewSessionPreset | null {
  const able = entries.flatMap((entry) => {
    const node = computerOf(entry.session, nodes)
    return node === undefined ? [] : [{ entry, node, where: `${entry.daemon.id} ${node ?? ''}` }]
  })
  if (!able.length) return null
  const counts = new Map<string, number>()
  for (const a of able) counts.set(a.where, (counts.get(a.where) ?? 0) + 1)
  const where = [...counts].sort((x, y) => y[1] - x[1])[0]![0]
  const there = able.filter((a) => a.where === where)
  const folders = new Map<string, number>()
  for (const { entry } of there) {
    const s = entry.session
    const folder = s.git?.repo ?? s.project_anchor ?? folderPath(s)
    folders.set(folder, (folders.get(folder) ?? 0) + 1)
  }
  const cwd = [...folders].sort((x, y) => y[1] - x[1])[0]?.[0] ?? ''
  const members = entries.map((e) => e.session).filter((s) => s.project === project)
  return { daemonId: there[0]!.entry.daemon.id, node: there[0]!.node, cwd, ...(team && members.length ? joins(project, members) : {}) }
}

const byRecent = (a: SessionEntry, b: SessionEntry) => (Date.parse(b.session.updated_at) || 0) - (Date.parse(a.session.updated_at) || 0)

/** Entries matching `predicate`, excluding the assistant, preferring listed sessions (non-archived/hidden)
 *  ordered by most recently active so active machines and folders win on ties. */
function scopedEntries(entries: SessionEntry[], predicate: (entry: SessionEntry) => boolean): SessionEntry[] {
  const real = entries.filter((e) => !isAssistant(e.session))
  const listed = real.filter((e) => placeOf(e.session) === 'listed' && predicate(e))
  const picked = listed.length ? listed : real.filter(predicate)
  return [...picked].sort(byRecent)
}

/** The runtime shared by every entry in `entries`, or undefined when none or mixed. */
function singleRuntime(entries: SessionEntry[]): string | undefined {
  const runtimes = new Set(entries.map((e) => e.session.runtime).filter(Boolean))
  return runtimes.size === 1 ? [...runtimes][0] : undefined
}

/** Most common startable computer among `entries`, with empty folder. */
function preferredComputer(entries: SessionEntry[], nodes: readonly string[]): NewSessionPreset | null {
  const able = entries.flatMap((entry) => {
    const node = computerOf(entry.session, nodes)
    return node === undefined ? [] : [{ entry, node, where: `${entry.daemon.id} ${node ?? ''}` }]
  })
  if (!able.length) return null
  const counts = new Map<string, number>()
  for (const a of able) counts.set(a.where, (counts.get(a.where) ?? 0) + 1)
  const where = [...counts].sort((x, y) => y[1] - x[1])[0]![0]
  const pick = able.find((a) => a.where === where)!
  return { daemonId: pick.entry.daemon.id, node: pick.node, cwd: '' }
}

const deviceLabelOf = (entry: SessionEntry) => deviceOf(entry.session) ?? NO_ENVIRONMENT
const folderLabelOf = (entry: SessionEntry) => homeOf(entry.session) ?? UNKNOWN_FOLDER

/** A new session prefilled from the current sidebar / chip scope (`query`): selected project, single-project
 *  chip, device and folder, device, agent, account or Headless source. Null when no scope narrows the list. */
export function presetForQuery(entries: SessionEntry[], nodes: readonly string[], query: SessionQuery): ScopedNewSession | null {
  const places = belongingsOf(entries)
  const chipProject =
    query.chip &&
    query.chip.projects.length === 1 &&
    query.chip.projects[0] !== OTHER &&
    !query.chip.sessions.length &&
    !query.chip.roles?.length
      ? query.chip.projects[0]
      : undefined

  let base: NewSessionPreset | null = null
  let label: string | null = null

  if (query.project) {
    const matched = scopedEntries(entries, (e) => {
      const place = places(e)
      return place.kind === 'project' && place.name === query.project
    })
    base = presetForProject(matched, nodes, query.project, true)
    if (base) label = `New session in ${query.project}`
  } else if (chipProject) {
    const matched = scopedEntries(entries, (e) => chipProjectOf(e, places) === chipProject)
    const isTeam = matched.some((e) => places(e).kind === 'project')
    base = presetForProject(matched, nodes, chipProject, isTeam)
    if (base) label = `New session in ${chipProject}`
  } else if (query.folder && query.folder !== UNKNOWN_FOLDER) {
    const workspaces = workspacesOf(entries)
    const inDevice = (e: SessionEntry) => !query.device || deviceLabelOf(e) === query.device
    const loose = workspaceOfLoose(query.folder)
    const worktreeMatches = scopedEntries(entries, (e) => inDevice(e) && worktreeOf(e.session)?.label === query.folder)
    if (worktreeMatches.length) {
      const worktree = worktreeOf(worktreeMatches[0]!.session)
      const path = worktree?.path ?? worktreeMatches[0]!.session.git?.worktree ?? undefined
      base = presetForFolder(worktreeMatches, nodes, path)
      if (base) label = `New session in ${worktree?.name ?? folderName(query.folder)}`
    } else if (loose) {
      const looseMatches = scopedEntries(entries, (e) => inDevice(e) && folderLabelOf(e) === loose && inWorkspace(e.session, workspaces))
      base = presetForFolder(looseMatches, nodes, looseMatches[0] ? folderPath(looseMatches[0].session) : undefined)
      if (base) label = `New session in ${folderName(loose)}`
    } else {
      const directMatches = scopedEntries(entries, (e) => inDevice(e) && folderLabelOf(e) === query.folder)
      if (directMatches.length) {
        const workspace = Boolean(query.device && isWorkspace(workspaces, query.device, query.folder))
        base = presetForFolder(directMatches, nodes, workspace ? folderPath(directMatches[0]!.session) : undefined)
        if (base) label = `New session in ${folderName(query.folder)}`
      } else if (query.device && isWorkspace(workspaces, query.device, query.folder)) {
        const nestedMatches = scopedEntries(entries, (e) => {
          if (!inDevice(e)) return false
          const at = folderLabelForPath(e.session.git?.repo ?? e.session.project_anchor ?? folderPath(e.session))
          return Boolean(at?.startsWith(`${query.folder}/`))
        })
        base = presetForFolder(nestedMatches, nodes, query.folder)
        if (base) label = `New session in ${folderName(query.folder)}`
      }
    }
  }

  if (!base && query.device) {
    const matched = scopedEntries(entries, (e) => deviceLabelOf(e) === query.device)
    base = presetForDevice(matched, nodes)
    if (base) label = `New session in ${query.device}`
  }

  let runtime: string | undefined
  if (query.agent) {
    const matched = scopedEntries(entries, (e) => agentOf(e.session) === query.agent)
    runtime = matched[0]?.session.runtime ?? Object.entries(AGENTS).find(([, name]) => name === query.agent)?.[0] ?? query.agent
    label ??= `New ${query.agent} session`
  }

  let account: string | undefined
  if (query.account && query.account !== UNKNOWN_ACCOUNT) {
    account = query.account
    const matched = scopedEntries(entries, (e) => accountOf(e.session) === query.account)
    runtime ??= singleRuntime(matched)
    base ??= preferredComputer(matched, nodes)
    label ??= `New session (${query.account})`
  }

  let headless: boolean | undefined
  if (query.source === 'Headless') {
    headless = true
    const matched = scopedEntries(entries, (e) => sourceOf(e.session) === 'Headless')
    runtime ??= singleRuntime(matched)
    label ??= 'New headless session'
  }

  if (!base && !runtime && !account && !headless) return null
  return {
    preset: {
      daemonId: base?.daemonId ?? '',
      node: base?.node ?? null,
      cwd: base?.cwd ?? '',
      ...(base?.project ? { project: base.project } : {}),
      ...(runtime ? { runtime } : {}),
      ...(account ? { account } : {}),
      ...(headless ? { headless } : {}),
    },
    label: label ?? 'New session',
  }
}

function normalizePath(path: string): string {
  const trimmed = path.trim()
  if (!trimmed) return ''
  return trimmed.replace(/\/+$/, '') || '/'
}

function sameOrInside(path: string, root: string): boolean {
  if (!path || !root) return false
  if (path === root) return true
  return root === '/' ? path.startsWith('/') : path.startsWith(`${root}/`)
}

/** Whether `cwd` still belongs to the folder(s) `preset` started with (including subdirectories, and matching
 *  home-shortened `~` spellings across machines). Used so editing Directory to an unrelated folder does not
 *  silently bind the new session to the preset's team project. */
export function matchesPresetFolder(cwd: string, home: string | null, preset: NewSessionPreset): boolean {
  const roots = [preset.cwd, ...(preset.places?.map((p) => p.cwd) ?? [])].filter(Boolean)
  if (!roots.length) return !cwd.trim()
  const raw = normalizePath(cwd)
  if (!raw) return false
  const expanded = normalizePath(expandHome(raw, home))
  const labeled = normalizePath(folderLabelForPath(raw, home) ?? raw)
  return roots.some((root) => {
    const rootRaw = normalizePath(root)
    const rootExpanded = normalizePath(expandHome(rootRaw, home))
    const rootLabeled = normalizePath(folderLabelForPath(rootRaw, home) ?? rootRaw)
    return sameOrInside(raw, rootRaw) || sameOrInside(expanded, rootExpanded) || sameOrInside(labeled, rootLabeled)
  })
}
