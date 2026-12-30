import { folderLabelForPath } from '@/lib/folder-paths'
import type { Session } from '@/lib/api/types'
import { ago } from '@/lib/time'
import { agentOf, folderOf, folderPath, machineShown, NO_ENVIRONMENT, roleNameOf, sourceOf, workingFolderPath } from './facets'

/** One line of a session's details: what it is, its value as said ("—" when it has none), and, for a
 *  path or an id, the text a copy button puts on the clipboard. */
export interface Detail {
  label: string
  value: string
  code?: boolean
  copy?: string
}

/** The model a session works with now and its effort, as one text in two parts: the effort last, which a narrow
 *  line cuts only once the model is (`CutHead`). Null: not known. */
export function modelInUse(session: Session): { head: string; tail: string; text: string; title: string } | null {
  const using = session.in_use
  if (!using) return null
  const tail = using.effort ? `\u00a0· ${using.effort}` : '' // no-break: the tail starts its own box, which drops a plain space
  return {
    head: tail ? using.model : '',
    tail: tail || using.model,
    text: using.model + tail,
    title: `Model: ${using.model}${using.effort ? `, effort: ${using.effort}` : ''}`,
  }
}

/** Compact label, preview detail, and tooltip for enabled, approved triggers delivering to this session. */
export function activeTriggersLabel(session: Session): { text: string; detail: string | null; title: string } | null {
  const active = session.active_triggers
  if (!active?.length) return null
  const text = active.length === 1 ? active[0]!.name : `${active.length} triggers`
  const detail =
    active.length === 1
      ? active[0]!.instruction?.trim() || null
      : active
          .map((t) => t.name)
          .filter(Boolean)
          .join(', ')
  const list = active.map((t) => (t.instruction ? `${t.name} — ${t.instruction}` : t.name)).join('\n')
  return { text, detail, title: `Active trigger${active.length > 1 ? 's' : ''}: ${list}` }
}

/** The tags under a session's name: its role's name, its project, its machine, the model it works with; each
 *  with what its tooltip says. One it does not have is left out. */
export function headerTags(session: Session): { key: 'role' | 'project' | 'machine' | 'model'; text: string; title: string }[] {
  const role = roleNameOf(session)
  const project = session.project?.trim()
  const machine = machineShown(session)
  const model = modelInUse(session)
  return [
    role ? { key: 'role' as const, text: role, title: session.team_role!.trim() } : null,
    project ? { key: 'project' as const, text: project, title: `Project: ${project}` } : null,
    machine ? { key: 'machine' as const, text: machine, title: `Machine: ${machine}` } : null,
    model ? { key: 'model' as const, text: model.text, title: model.title } : null,
  ].filter((t) => t !== null)
}

const NONE = '—'

/** A time as said in the details: the date and time here, and how long ago. */
export const when = (iso: string | null | undefined, now = Date.now()) => {
  if (!iso) return NONE
  const since = ago(iso, now)
  return `${new Date(iso).toLocaleString()} (${since === 'now' ? 'just now' : `${since} ago`})`
}

/** Where the project came from (`project_source`), said as it is, and marked when muxtower worked it out. */
function projectFrom(session: Session): string {
  if (!session.project_source) return NONE
  return session.project_auto ? `${session.project_source} (worked out by muxtower)` : session.project_source
}

/** Every fact about a session, each the same way: none left out because it is the usual one. The ones
 *  only some sessions have (where its agent went since, the tmux pane, its repository) come where they are
 *  known; the rest are always there, "—" when not known. */
export function sessionDetails(session: Session, now = Date.now()): Detail[] {
  const using = session.in_use ?? session // else what it was started with (an older machine's, an archived one)
  const git = session.git
  const working = workingFolderPath(session)
  const tmux = session.tmux_session ? [session.tmux_session, session.tmux_pane].filter(Boolean).join(' ') : null
  const rows: (Detail | null)[] = [
    { label: 'Role', value: session.team_role?.trim() || NONE },
    { label: 'Note', value: session.team_note?.trim() || NONE },
    { label: 'Project', value: session.project || NONE },
    { label: 'Project from', value: projectFrom(session) },
    { label: 'Machine', value: machineShown(session) ?? NO_ENVIRONMENT },
    session.node ? { label: 'Reached through', value: session.node } : null,
    session.account ? { label: 'Account', value: session.account } : null,
    { label: 'Agent', value: agentOf(session) },
    { label: 'Folder', value: folderOf(session) ?? NONE, code: true, copy: folderPath(session) || undefined },
    working
      ? {
          label: 'Working in',
          value: folderLabelForPath(working) ?? working,
          code: true,
          copy: working,
        }
      : null,
    { label: 'Permission mode', value: session.permission_mode || NONE },
    session.active_triggers?.length
      ? {
          label: 'Triggers',
          value: session.active_triggers.map((t) => (t.instruction ? `${t.name} — ${t.instruction}` : t.name)).join('; '),
        }
      : null,
    using.model ? { label: 'Model', value: using.model, code: true } : null,
    using.effort ? { label: 'Effort', value: using.effort } : null,
    { label: 'Started by', value: sourceOf(session) },
    session.origin ? { label: 'Origin', value: session.origin } : null,
    tmux ? { label: 'tmux', value: tmux, code: true } : null,
    git ? { label: 'Repository', value: git.remote || (folderLabelForPath(git.repo) ?? git.repo), code: true } : null,
    git ? { label: 'Branch', value: git.branch ?? 'detached', code: true } : null,
    git && git.worktree !== git.repo
      ? { label: 'Worktree', value: folderLabelForPath(git.worktree) ?? git.worktree, code: true, copy: git.worktree }
      : null,
    { label: 'Created', value: when(session.created_at, now) },
    { label: 'Last activity', value: when(session.output_at ?? session.updated_at, now) },
    { label: 'Session id', value: session.id, code: true, copy: session.id },
    { label: 'Remote id', value: session.remote_id || NONE, code: true, copy: session.remote_id || undefined },
  ]
  // No value: the plain "—" (in the code font it reads as a narrower dash than the other rows').
  return rows.filter((r) => r !== null).map((r) => (r.value === NONE ? { ...r, code: false } : r))
}
