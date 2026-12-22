/** A project's team, as a card shows it: every known session of the project (team project, `my_team`'s),
 *  on every device, not only the one whose row it is shown on. */
import { belongingsOf } from './belongs'
import { OTHER, chipProjectOf, type ChipGroup } from './chip-groups'
import { folderPath, placeOf, type SessionEntry } from './facets'
import { compareEntries } from './query'

/** The team project of the sessions a row lists, when they all have the same one (not a folder of projects, whose
 *  row holds several). */
export function projectOfRow(rowEntries: SessionEntry[]): string | null {
  const projects = new Set(rowEntries.map((e) => e.session.project ?? null))
  const [only] = projects
  return projects.size === 1 ? only : null
}

/** The sessions of a project, those needing the owner first, then the most recently active. Archived
 *  and interrupted ones are no team members. */
export function teamOf(entries: SessionEntry[], project: string): SessionEntry[] {
  return entries
    .filter((e) => e.session.project === project && (placeOf(e.session) === 'listed' || placeOf(e.session) === 'hidden'))
    .sort(compareEntries)
}

/** Where a new session of the project starts: the folder of its latest session on that device (its
 *  repository's main folder, else where the project sits, else its folder). */
export function folderToStart(members: SessionEntry[], device?: string): { entry: SessionEntry; cwd: string } | null {
  const entry = members.find((m) => !device || (m.session.machine ?? '') === device) ?? members[0]
  if (!entry) return null
  const s = entry.session
  return { entry, cwd: s.git?.repo ?? s.project_anchor ?? folderPath(s) }
}

/** The team project of the sessions a chip's project holds, when they share one. */
export function teamProject(entries: SessionEntry[], project: string): string | null {
  if (project === OTHER) return null
  const places = belongingsOf(entries)
  const projects = new Set(entries.filter((e) => chipProjectOf(e, places) === project).map((e) => e.session.project ?? null))
  const [only] = projects
  return projects.size === 1 ? only : null
}

/** The teams a group of projects reaches: its projects' (in its order, Other left out), then those of the
 *  single sessions it holds; each once, and only a project some known session is in. */
export function teamsOfGroup(group: ChipGroup, entries: SessionEntry[]): string[] {
  const fromProjects = group.projects.map((p) => teamProject(entries, p))
  const fromSessions = group.sessions.map((id) => entries.find((e) => e.session.id === id)?.session.project ?? null)
  return [...new Set([...fromProjects, ...fromSessions])].filter((p): p is string => Boolean(p) && teamOf(entries, p!).length > 0)
}
