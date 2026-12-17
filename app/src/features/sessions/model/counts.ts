/** Counts for the navigation (per view, device and folder, agent, source, account) and the folders a new
 *  session is offered, over the same labels as the list's query. */
import { shortenHome } from '@/lib/folder-paths'
import {
  NO_ENVIRONMENT,
  UNKNOWN_ACCOUNT,
  UNKNOWN_FOLDER,
  accountsDiffer,
  agentsDiffer,
  compareAgents,
  folderPath,
  isAssistant,
  markAmong,
  placeOf,
  statusOf,
  type RuntimeMark,
  type SessionEntry,
} from './facets'
import { OTHER_PLACE, belongingsOf } from './belongs'
import { withRepositories } from './folders'
import { isWorkspace, looseIn, workspacesOf } from './workspaces'
import { anchorOf, homeKind, worktreeOf, type PlaceKind } from './places'
import { SOURCE_ORDER, accountLabel, agentLabel, deviceLabel, folderLabel, orderBy, projectLabel, sourceLabel, type View } from './query'
import { needsYou } from '@/lib/needs-you'

export interface Facet {
  label: string
  count: number
  /** How many of them need you. */
  needs: number
  /** A worktree: the repository it is listed under, its name there (its branch), and its folder. */
  under?: string
  name?: string
  title?: string
  kind?: PlaceKind
  /** A project: the folder it sits in (`anchorOf`). */
  at?: string
  /** Listed after the others under its parent (a workspace's "Other"). */
  last?: boolean
  /** An agent: its runtime's mark, from one of its sessions. */
  mark?: RuntimeMark | null
}

export interface DeviceFacet extends Facet {
  folders: Facet[]
  /** What it is shown as: the machine's label, else `label` (its name, which filters by). */
  shown: string
}

export interface Facets {
  views: Record<View, number>
  /** Each device with its folders: where things run, then what they work on. */
  devices: DeviceFacet[]
  /** Empty when every session is the same agent. */
  agents: Facet[]
  sources: Facet[]
  /** Empty when every session runs as the same account (or none says). */
  accounts: Facet[]
  /** The projects they work on across devices (where they belong, `belongs.ts`; a folder is none), the most
   *  sessions first. */
  projects: Facet[]
}

function facet(entries: SessionEntry[], labelOf: (e: SessionEntry) => string, last: string): Facet[] {
  const by = new Map<string, SessionEntry[]>()
  for (const entry of entries) {
    const label = labelOf(entry)
    by.set(label, [...(by.get(label) ?? []), entry])
  }
  const counts = [...by].map(([label, held]): Facet => ({ label, count: held.length, needs: needingYou(held) }))
  return counts.sort((a, b) => Number(a.label === last) - Number(b.label === last) || b.count - a.count || a.label.localeCompare(b.label))
}

/** How many need you among `entries`: the one count every "need you" says (the Needs you chip, a header's
 *  badge). Sessions, forks among them (a fork's prompt is one too), the assistant aside (it is pinned apart). */
export const needingYou = (entries: readonly SessionEntry[]): number =>
  entries.filter((e) => !isAssistant(e.session) && needsYou(e.session)).length

/** Counts for the navigation: per view, per device and its folders, per agent, per source. The assistant is not
 *  counted, nor are hidden or archived sessions anywhere but in their own view. */
export function facetsOf(entries: SessionEntry[]): Facets {
  let found = facetsCache.get(entries)
  if (!found) facetsCache.set(entries, (found = countFacets(entries)))
  return found
}
/** Per list of entries (a new one whenever a session changes): the sidebar, the list, the panes and the
 *  dialogs ask for the same counts on every render of each. Read only. */
const facetsCache = new WeakMap<SessionEntry[], Facets>()

function countFacets(entries: SessionEntry[]): Facets {
  const counted = entries.filter((e) => !isAssistant(e.session) && placeOf(e.session) === 'listed')
  const places = belongingsOf(entries)
  const workspaces = workspacesOf(entries) // among every known session, as `places`
  return {
    views: {
      all: counted.length,
      needs: needingYou(counted),
      unread: counted.filter((e) => statusOf(e.session) === 'unread').length,
      working: counted.filter((e) => statusOf(e.session) === 'working').length,
      hidden: entries.filter((e) => placeOf(e.session) === 'hidden').length,
      archived: entries.filter((e) => placeOf(e.session) === 'archived').length,
      interrupted: entries.filter((e) => placeOf(e.session) === 'interrupted').length,
    },
    projects: facet(
      counted.filter((e) => projectLabel(e, places)),
      (e) => projectLabel(e, places)!,
      '',
    ),
    devices: facet(counted, deviceLabel, NO_ENVIRONMENT).map((device) => {
      const here = counted.filter((e) => deviceLabel(e) === device.label)
      const worktrees = facet(
        here.filter((e) => worktreeOf(e.session)),
        (e) => worktreeOf(e.session)!.label,
        '',
      ).map((f) => {
        const worktree = worktreeOf(here.find((e) => worktreeOf(e.session)?.label === f.label)!.session)!
        return { ...f, under: worktree.under, name: worktree.name, title: worktree.path, kind: 'worktree' as const }
      })
      const homes = facet(
        here.filter((e) => !worktreeOf(e.session)),
        folderLabel,
        UNKNOWN_FOLDER,
      ).map((f) => {
        const session = here.find((e) => folderLabel(e) === f.label)!.session
        return { ...f, kind: homeKind(session), at: anchorOf(session) }
      })
      // A workspace (a folder holding repositories) only holds: its loose sessions are its "Other".
      const placed = homes.flatMap((f): Facet[] =>
        f.kind === 'folder' && isWorkspace(workspaces, device.label, f.label)
          ? [
              { ...f, count: 0, needs: 0 },
              { label: looseIn(f.label), count: f.count, needs: f.needs, under: f.label, name: OTHER_PLACE, kind: 'folder', last: true },
            ]
          : [f],
      )
      const folders = withRepositories<Facet>([...placed, ...worktrees], (label) => ({
        label,
        count: 0,
        needs: 0,
        kind: 'repository',
      }))
      // Like the list: a lone "Unknown folder" is no second level.
      const shown = here.map((e) => e.session.machine_label).find(Boolean) ?? device.label
      return { ...device, shown, folders: folders.length === 1 && folders[0].label === UNKNOWN_FOLDER ? [] : folders }
    }),
    agents: agentsDiffer(counted.map((e) => e.session))
      ? facet(counted, agentLabel, '')
          .sort((a, b) => compareAgents(a.label, b.label))
          .map((f) => ({ ...f, mark: markAmong(counted.filter((e) => agentLabel(e) === f.label)) }))
      : [],
    sources: facet(counted, sourceLabel, '').sort((a, b) => orderBy(SOURCE_ORDER)(a.label, b.label)),
    accounts: accountsDiffer(counted.map((e) => e.session)) ? facet(counted, accountLabel, UNKNOWN_ACCOUNT) : [],
  }
}

/** Folders where sessions of one daemon run on its own machine, or on one of its nodes (where a new
 *  session would start), the most used first: what the New session dialog suggests. */
export function folderSuggestions(
  entries: SessionEntry[],
  daemonId: string,
  node: string | null = null,
  home: string | null = null,
): Facet[] {
  const local = entries.filter(
    (e) => e.daemon.id === daemonId && (e.session.node ?? null) === node && e.session.on_host && folderPath(e.session),
  )
  return facet(
    local,
    (e) => {
      const path = folderPath(e.session).replace(/\/+$/, '') || '/'
      return shortenHome(path, home)
    },
    '',
  )
}
