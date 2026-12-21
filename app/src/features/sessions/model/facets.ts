/**
 * The ways a session is classified: what it needs (status), where it runs (device), what it works on
 * (folder), which agent it is, how it was started (source) and which account it runs as. Pure functions over the API's Session, so every list,
 * filter and count agrees.
 */
import { folderLabelForPath } from '@/lib/folder-paths'
import { listingOf } from '@/lib/api/listing'
import type { Listing, Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { needsYou } from '@/lib/needs-you'

/** A session together with the daemon that reported it (ids are unique per daemon only). */
export interface SessionEntry {
  key: string
  daemon: Daemon
  session: Session
}

export const entryKey = (daemonId: string, sessionId: string) => `${daemonId}/${sessionId}`

// --- status -------------------------------------------------------------------------------------

/** What a session wants from the owner, most pressing first: it is blocked on them; it failed; it
 *  finished and they have not looked yet (what to pick up next); it is working; nothing. */
export type Status = 'needs' | 'error' | 'unread' | 'working' | 'idle'

export const STATUSES: { id: Status; label: string }[] = [
  { id: 'needs', label: 'Needs you' },
  { id: 'error', label: 'Errors' },
  { id: 'unread', label: 'Finished, unread' },
  { id: 'working', label: 'Working' },
  { id: 'idle', label: 'Idle' },
]

// A daemon with goals sends the active objective (or "active") and labels paused or limited goals.
// Keep this projection in the UI. Turn completion, input and session actions rely on the real state.
const inactiveGoal = /^(?:paused|blocked|usage limited|budget limited|completed)(?:$| · )/i

export function displayState(session: Session & { goal?: string | null }): Session['state'] {
  const { state } = session
  if ((state !== 'idle' && state !== 'unknown') || !session.goal || standingOf(session) || needsYou(session)) return state
  const goal = session.goal.trim()
  return goal && !inactiveGoal.test(goal) ? 'busy' : state
}

export function statusOf(session: Session): Status {
  if (needsYou(session)) return 'needs'
  if (session.state === 'error') return 'error'
  if (displayState(session) === 'busy') return 'working'
  return session.unread ? 'unread' : 'idle'
}

/** Where a session is listed: with the others, or set aside under Hidden or Archived (each only there). */
export type Place = Listing | 'interrupted'

export const placeOf = (session: Session): Place => (session.interrupted_at && !session.sleeping ? 'interrupted' : listingOf(session))

/** What a session is when its agent's state does not say it (its header shows this in place of the state):
 *  interrupted or archived (its place, `placeOf`), else offline (its node is); null otherwise. */
export type Standing = 'sleeping' | 'interrupted' | 'archived' | 'offline'

export function standingOf(session: Session): Standing | null {
  const place = placeOf(session)
  if (place === 'interrupted' || place === 'archived') return place
  return session.offline ? 'offline' : session.sleeping ? 'sleeping' : null
}

export const STANDING_LABEL: Record<Standing, string> = {
  sleeping: 'Sleeping',
  interrupted: 'Interrupted',
  archived: 'Archived',
  offline: 'Offline',
}

// --- device -------------------------------------------------------------------------------------

/** Sessions whose source names no machine (the Claude desktop app's, for one) and no folder that tells
 *  one: said as it is, for the owner to place them (`capabilities.place`). */
export const NO_ENVIRONMENT = 'No environment'

/** The kind of machine a path belongs to, for sessions no daemon runs: the best name we have. */
function platformOf(cwd: string | undefined): string | null {
  if (!cwd) return null
  if (cwd.startsWith('/Users/')) return 'Mac'
  if (/^[A-Za-z]:[\\/]/.test(cwd)) return 'Windows'
  return cwd.startsWith('/') ? 'Linux' : null
}

/** The machine a session runs on: as its daemon names it, else the kind of machine its folder is on;
 *  null when neither is known. */
export const deviceOf = (session: Session): string | null => session.machine || platformOf(session.cwd)

/** The machine as the owner sees it: its label (Settings › Machines), else `deviceOf`. Only shown: filters,
 *  places and links go by `deviceOf`, the machine's name. */
export const machineShown = (session: Session): string | null => (session.machine && session.machine_label) || deviceOf(session)

// --- folder -------------------------------------------------------------------------------------

export const UNKNOWN_FOLDER = 'Unknown folder'

/** The folder spelling the owning daemon chose for display and grouping. */
export const folderPath = (session: Session): string => session.folder_cwd ?? session.cwd

/** The deeper working folder in the same spelling as the starting folder, when its source gave both. */
export function workingFolderPath(session: Session): string | null | undefined {
  const path = session.working_dir
  const raw = session.cwd?.replace(/\/+$/, '')
  const shown = folderPath(session)?.replace(/\/+$/, '')
  if (path && raw && shown && shown !== raw && (path === raw || path.startsWith(raw + '/'))) {
    return shown + path.slice(raw.length)
  }
  return path
}

export function folderOf(session: Session): string | null {
  return folderLabelForPath(folderPath(session))
}

/** The last part of the folder: what a row has room for. */
export const folderName = (folder: string) => folder.split('/').filter(Boolean).pop() ?? folder

/** Short names for a set of folders: the last part, or as many trailing parts as tell them apart. */
export function shortFolderNames(folders: string[]): Map<string, string> {
  const parts = new Map(folders.map((f) => [f, f.split('/').filter(Boolean)]))
  const short = (f: string, n: number) => parts.get(f)!.slice(-n).join('/') || f
  const names = new Map<string, string>()
  for (const folder of folders) {
    let n = 1
    while (n < parts.get(folder)!.length && folders.some((o) => o !== folder && short(o, n) === short(folder, n))) n += 1
    names.set(folder, short(folder, n))
  }
  return names
}

// --- project ------------------------------------------------------------------------------------

/** Its project as the hub keeps it, whatever gave it (set, or worked out from git), when that is what places
 *  it: not a project worked out only from its folder's name, which the folder says better. */
export const projectOf = (session: Session): string | null =>
  session.project && session.project_source !== 'folder' ? session.project : null

/** What a session works on, the same on every device: its project (`projectOf`), else its git repository
 *  (its remote's owner/repo, else its main folder's name: a worktree is its repository's); null when it has
 *  neither. The first step of where a session belongs (`belongs.ts`), which is how anything places it. */
export function projectGroupOf(session: Session): string | null {
  const project = projectOf(session)
  if (project) return project
  const git = session.git
  if (git) return git.remote || folderName(git.repo)
  return null
}

// --- role -------------------------------------------------------------------------------------

/** Where a role's name ends and what it is for begins: a dash with spaces round it ("PM — 只读…",
 *  "worker - …"), a colon ("g2 worker: glasses"), an opening bracket ("PM（只读）"). A dash inside a
 *  word ("g2-worker") is part of the name. */
const ROLE_END = /\s*[—–]\s*|\s+-\s+|\s*[:：（(]/

/** How long a role is shown where it shares a line (a row's meta line, a header's subtitle). */
export const ROLE_SHOWN = 60

/** A role as a line shows it: whole up to `ROLE_SHOWN` characters, else cut at a word with an ellipsis (the
 *  Team dialog shows it all). Null for no role. */
export function roleShown(session: Session): string | null {
  const role = session.team_role?.trim()
  if (!role) return null
  if (role.length <= ROLE_SHOWN) return role
  const cut = role.slice(0, ROLE_SHOWN - 1)
  const space = cut.lastIndexOf(' ')
  return `${(space > ROLE_SHOWN / 2 ? cut.slice(0, space) : cut).trimEnd()}…`
}

/** The leading name of a role as written ("PM — 只读：…" → "PM"); null for no role. */
export function roleNameOf(session: Session): string | null {
  const name = session.team_role?.split(ROLE_END)[0]?.trim()
  return name || null
}

/** A role as it is filtered and grouped by: its leading name without case ("pm"), the same for every
 *  project's PM; null for no role. */
export const roleKeyOf = (session: Session): string | null => roleNameOf(session)?.toLowerCase() ?? null

const capitals = (text: string) => [...text].filter((c) => c !== c.toLowerCase()).length

/** How each role key is shown: as its sessions write it most; a tie to the more capitalised ("PM" over "pm"). */
export function roleLabels(sessions: Session[]): Map<string, string> {
  const counts = new Map<string, Map<string, number>>()
  for (const session of sessions) {
    const name = roleNameOf(session)
    if (!name) continue
    const key = name.toLowerCase()
    const ways = counts.get(key) ?? new Map<string, number>()
    ways.set(name, (ways.get(name) ?? 0) + 1)
    counts.set(key, ways)
  }
  return new Map(
    [...counts].map(([key, ways]) => [
      key,
      [...ways].reduce((a, b) => (b[1] > a[1] || (b[1] === a[1] && capitals(b[0]) > capitals(a[0])) ? b : a))[0],
    ]),
  )
}

// --- source -------------------------------------------------------------------------------------

export const SOURCES = ['muxtower', 'tmux', 'Headless', 'CLI', 'Desktop app', 'IDE', 'Mobile app', 'Web', 'SDK'] as const

/** A source's kind, as code tells them apart (its words, `sourceOf`, are for people and may change). */
export type SourceKindId = 'launched' | 'adopted' | 'headless' | 'cli' | 'desktop' | 'ide' | 'mobile' | 'web' | 'sdk' | 'remote_control'

/** How each kind is said (the list's source filter and grouping, the sidebar's Sources). */
export const SOURCE_LABEL: Record<SourceKindId, string> = {
  launched: 'muxtower',
  adopted: 'tmux',
  headless: 'Headless',
  cli: 'CLI',
  desktop: 'Desktop app',
  ide: 'IDE',
  mobile: 'Mobile app',
  web: 'Web',
  sdk: 'SDK',
  remote_control: 'Remote Control',
}

/** The kind said as `label`, if it is one (the sidebar knows sources by their words). */
export const kindOfLabel = (label: string): SourceKindId | null =>
  (Object.keys(SOURCE_LABEL) as SourceKindId[]).find((k) => SOURCE_LABEL[k] === label) ?? null

const ORIGINS: [RegExp, SourceKindId][] = [
  [/desktop/, 'desktop'],
  [/android|ios|mobile/, 'mobile'],
  [/vscode|jetbrains|ide\b/, 'ide'],
  [/sdk/, 'sdk'],
  [/web|claude_ai/, 'web'],
  [/cli/, 'cli'],
]

/** How the session was started, as a kind: by muxtower (in tmux, or headless: no terminal), found in tmux,
 *  or (Remote Control) from which app. A tmux session that also runs Remote Control counts as tmux: that is
 *  where you find it. Null: a Remote Control origin the app does not know yet (`sourceOf` says it as given). */
export function sourceKindOf(session: Session): SourceKindId | null {
  if (session.source === 'launched') return 'launched'
  if (session.source === 'adopted') return 'adopted'
  // Headless as its source says (`capabilities.headless`; the hub sets it for an older node's headless threads).
  if (session.capabilities?.headless) return 'headless'
  const origin = session.origin?.toLowerCase()
  if (!origin) return 'remote_control'
  return ORIGINS.find(([pattern]) => pattern.test(origin))?.[1] ?? null
}

/** How the session was started, in words (`sourceKindOf`); an origin the app does not know, as given. */
export function sourceOf(session: Session): string {
  const kind = sourceKindOf(session)
  return kind ? SOURCE_LABEL[kind] : session.origin!.toLowerCase()
}

// --- agent --------------------------------------------------------------------------------------

/** Which agent the session is (Claude Code, Codex…), as its runtime's TOML names it (`runtime_label`); an
 *  older daemon sends none: the runtime's name. */
export const agentOf = (session: Session): string => session.runtime_label || session.runtime

/** Agents by name. */
export const compareAgents = (a: string, b: string) => a.localeCompare(b)

/** A runtime's mark (`RuntimeInfo.icon`, `Session.runtime_icon`) and the daemon that serves it. */
export interface RuntimeMark {
  runtime?: string
  daemonId: string
  id: string
}

/** The mark of a session's runtime, if its daemon has one. */
export const markOf = (entry: SessionEntry): RuntimeMark | null =>
  entry.session.runtime_icon ? { daemonId: entry.daemon.id, id: entry.session.runtime_icon, runtime: entry.session.runtime } : null

/** The mark of the first of these sessions that has one (they run one agent: a group or a filter of it). */
export const markAmong = (entries: SessionEntry[]): RuntimeMark | null => {
  for (const entry of entries) {
    const mark = markOf(entry)
    if (mark) return mark
  }
  return null
}

/** Whether agents are worth showing on every row: only when the sessions are not all the same agent. */
export const agentsDiffer = (sessions: Session[]) => new Set(sessions.map((s) => s.runtime)).size > 1

// --- account ------------------------------------------------------------------------------------

export const UNKNOWN_ACCOUNT = 'Unknown account'

/** The account its agent runs as (an email, or "API key"), as its daemon knows it. */
export const accountOf = (session: Session): string => session.account ?? UNKNOWN_ACCOUNT

/** Whether accounts are worth showing at all: only when the sessions run as more than one. */
export const accountsDiffer = (sessions: Session[]) => new Set(sessions.map((s) => s.account).filter(Boolean)).size > 1

export const isAssistant = (session: Session) => session.role === 'concierge'

/** Seen and answered: nothing about it waits for the owner (its notifications can go). */
export const isSettled = (session: Session) => !session.unread && !needsYou(session)

/** A Remote Control session open in Claude's desktop app: Claude Code there holds a message muxtower sends
 *  (one not from the owner's own apps) until Deliver is clicked there. */
export const inDesktopApp = (session: Session): boolean => session.source === 'remote_control' && sourceOf(session) === 'Desktop app'

/** Where such a session's messages wait: "the Claude app on <machine>". */
const claudeAppOn = (session: Session) => `the Claude app on ${machineShown(session) ?? 'its computer'}`

/** Said under a message the agent has not taken in yet (a `pending` prompt). */
export const waitingNote = (session: Session): string =>
  inDesktopApp(session) ? `Waiting for Deliver in ${claudeAppOn(session)}` : 'Not taken in yet'

/** Said by the message box of a session whose messages wait for Deliver, or null. */
export const composerNote = (session: Session): string | null =>
  inDesktopApp(session) ? `This session is open in ${claudeAppOn(session)}: messages wait for Deliver there` : null
