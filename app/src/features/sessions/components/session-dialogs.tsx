import { Archive, EyeOff, Trash2 } from 'lucide-react'
import type { ReactNode } from 'react'
import { ConfirmDialog, type ConfirmWeight } from '@/components/ui/confirm-dialog'
import type { Session } from '@/lib/api/types'
import { useArchiveSession, useTerminateSession } from '../api/use-session-mutations'
import { useHideSession } from '../api/use-session-marks'
import { inDesktopApp, statusOf } from '../model/facets'
import { runtimeLabel } from '@/lib/agent-state'

/** The confirmations of a session's actions (`session-actions.tsx`). */
interface Mutation {
  mutate: (variables: undefined, options: { onSuccess: () => void }) => void
  isPending: boolean
  error: Error | null
  reset: () => void
}

/** Asks before a session's action, then runs it: `onDone` after it worked. */
function SessionConfirm({
  mutation,
  onClose,
  onDone,
  ...rest
}: {
  weight: ConfirmWeight
  title: string
  description: string
  action: ReactNode
  mutation: Mutation
  onClose: () => void
  onDone?: () => void
}) {
  return (
    <ConfirmDialog
      {...rest}
      progress={mutation}
      onCancel={onClose}
      onConfirm={() =>
        mutation.mutate(undefined, {
          onSuccess: () => {
            onClose()
            onDone?.()
          },
        })
      }
    />
  )
}

export interface DialogProps {
  daemonId: string
  session: Session
  onClose: () => void
  onDone?: () => void
}

/** What archiving does here: where the session runs decides what ends. */
function archiveEffect(session: Session): string {
  const kept = 'Its conversation stays readable under Archived.'
  if (session.sleeping) return `This sleeping session moves to Archived. ${kept}`
  if (session.interrupted_at) return `Nothing of it runs since the restart: it moves to Archived. ${kept}`
  // a pane that is also a thread of its agent's shared server (Codex's) keeps its thread: only the pane closes
  // a pane linked to its agent's own server is not on Remote Control: a daemon says so (`remote_control`); one
  // before the field meant it by a remote id that is no shared thread's
  const remoteControl = session.capabilities.remote_control ?? (!!session.remote_id && !session.capabilities.linked_thread)
  if (session.tmux_pane && remoteControl) return `This ends the agent, closes its tmux pane and archives it on Remote Control. ${kept}`
  if (session.tmux_pane) return `This ends the agent and closes its tmux pane. ${kept}`
  if (session.capabilities.archive_ends_agent_history) return `This archives the thread in ${runtimeLabel(session)}, which ends it. ${kept}`
  return `This archives it on Remote Control, which ends the agent. ${kept}`
}

/** What a session is in the middle of, said before archiving it: working, or waiting on a question or an
 *  approval (`statusOf`, as the list says it); null when idle (or anything else), or nothing runs any more. */
function midTask(session: Session): string | null {
  if (session.interrupted_at) return null
  const status = statusOf(session)
  if (status === 'working') return 'is working'
  if (status === 'needs') return 'is waiting on you'
  return null
}

/** Archive: `normal` while idle; while it works or waits on the owner, archiving cuts a task off, so it is
 *  `destructive` (Cancel first, ⌘↵), and says so. Read from the live session: a session that starts working
 *  while the dialog is open turns it destructive at once (the focus stays where it is). */
export function ArchiveDialog({ daemonId, session, ...rest }: DialogProps) {
  const busy = midTask(session)
  return (
    <SessionConfirm
      weight={busy ? 'destructive' : 'normal'}
      title={`Archive ${session.name}?`}
      description={busy ? `${session.name} ${busy}. Archiving stops its agent mid-task. ${archiveEffect(session)}` : archiveEffect(session)}
      action={
        <>
          <Archive /> Archive
        </>
      }
      mutation={useArchiveSession(daemonId, session.id)}
      {...rest}
    />
  )
}

/** Where a session muxtower cannot end runs (`capabilities.archive_ends` false: Claude's desktop app). */
const runsIn = (session: Session) => (inDesktopApp(session) ? "Claude's desktop app" : 'a Claude Code muxtower does not run')

/** Archive, for a session muxtower cannot end: says so, and hides it here instead. */
export function HideInsteadDialog({ daemonId, session, ...rest }: DialogProps) {
  const hide = useHideSession()
  const mutation: Mutation = {
    mutate: (_, options) => hide.mutate({ daemonId, sessionId: session.id, hidden: true }, options),
    isPending: hide.isPending,
    error: hide.error,
    reset: hide.reset,
  }
  return (
    <SessionConfirm
      // recoverable: Show brings it back
      weight="normal"
      title={`Hide ${session.name}?`}
      description={`It runs in ${runsIn(session)}, which muxtower cannot end: it stays there, and may go on working. Here it can only be hidden; to end it, archive it there.`}
      action={
        <>
          <EyeOff /> Hide
        </>
      }
      mutation={mutation}
      {...rest}
    />
  )
}

export function DeleteDialog({ daemonId, session, ...rest }: DialogProps) {
  return (
    <SessionConfirm
      // muxtower's copy of its history goes for good
      weight="destructive"
      title={`Delete ${session.name}?`}
      description="It deletes muxtower's copy: it leaves the archive, and its conversation is no longer shown here. Claude Code's own transcript on disk is not touched."
      action={
        <>
          <Trash2 /> Delete
        </>
      }
      mutation={useTerminateSession(daemonId, session.id)}
      {...rest}
    />
  )
}
