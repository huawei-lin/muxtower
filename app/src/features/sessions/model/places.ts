import { folderLabelForPath } from '@/lib/folder-paths'
import type { Session } from '@/lib/api/types'
import { folderOf, projectOf, workingFolderPath } from './facets'

/**
 * Where a session is listed under its device, one place each, in this order: its project as the daemon
 * keeps it (set by an agent or the owner, or worked out once from git: the one `my_team` says), unless that
 * is only its folder's name; else its repository (as the daemon read it on the session's machine:
 * `session.git`), its main folder holding every worktree and subfolder of it; else its folder, in the
 * folder tree. By the folder it started in (`cwd`), never where its agent went since (`working_dir`).
 */
export type PlaceKind = 'project' | 'repository' | 'worktree' | 'folder'

export { projectOf }

/** What kind of place `homeOf` is. */
export const homeKind = (session: Session): PlaceKind => (projectOf(session) ? 'project' : session.git ? 'repository' : 'folder')

export function homeOf(session: Session): string | null {
  const project = projectOf(session)
  if (project) return project
  if (session.git) return folderLabelForPath(session.git.repo)
  return folderOf(session)
}

export interface Worktree {
  /** Its folder, as `folderOf` shows it: its key in the lists and the URL. */
  label: string
  /** The repository's place (`homeOf`), which it is listed under. */
  under: string
  /** What it is called there: its branch, else its folder's name. */
  name: string
  /** Its folder in full, for a tooltip. */
  path: string
}

/** The worktree a session runs in, when that is not its repository's main one: under its project when git
 *  gave it one, under its repository otherwise; not when someone set its project (that is its place). */
export function worktreeOf(session: Session): Worktree | null {
  const git = session.git
  if (session.project_source === 'set' || !git || git.worktree === git.repo) return null
  const label = folderLabelForPath(git.worktree) ?? git.worktree
  const under = projectOf(session) ?? folderLabelForPath(git.repo) ?? git.repo
  return { label, under, name: git.branch ?? label.split('/').pop() ?? label, path: git.worktree }
}

/** Its project as said beside its name: as `my_team` says it, marked when muxtower worked it out. */
export const projectLabel = (session: Session): string | null =>
  session.project ? `${session.project}${session.project_auto ? ' (auto)' : ''}` : null

/** Where its agent works now, when deeper than where it started (and is listed): said, never moving it. */
export function workingIn(session: Session): string | null {
  const working = workingFolderPath(session)
  return working ? `working in ${folderLabelForPath(working)?.split('/').pop()}` : null
}

/** Where its project sits in the device's folder tree (`session.project_anchor`, as `folderOf` shows a
 *  folder), when it is listed by its project: the project is nested there like a repository. */
export const anchorOf = (session: Session): string | undefined =>
  projectOf(session) && session.project_anchor ? (folderLabelForPath(session.project_anchor) ?? undefined) : undefined

/** The same of a project's row that no session of its own made: all of them run in its worktrees. */
export const anchorOfProject = (entries: { session: Session }[], project: string): string | undefined =>
  entries.map(({ session }) => (projectOf(session) === project ? anchorOf(session) : undefined)).find(Boolean)
