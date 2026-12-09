import { Archive, EyeOff, Trash2 } from 'lucide-react'
import type { ReactNode } from 'react'
import { ConfirmDialog, type ConfirmWeight } from '@/components/ui/confirm-dialog'
import type { Session } from '@/lib/api/types'
import { useArchiveSession, useTerminateSession } from '../api/use-session-mutations'
import { useHideSession } from '../api/use-session-marks'
import { inDesktopApp } from '../model/facets'

/** The confirmations of a session's actions (`session-actions.tsx`). */
interface Mutation {
  mutate: (variables: undefined, options: { onSuccess: () => void }) => void
  isPending: boolean
  error: Error | null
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
      pending={mutation.isPending}
      error={mutation.error}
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
  if (session.interrupted_at) return `Nothing of it runs since the restart: it moves to Archived. ${kept}`
  // a pane that is also a thread of its agent's shared server (Codex's) keeps its thread: only the pane closes
  if (session.tmux_pane && session.remote_id && !session.capabilities.linked_thread)
    return `This ends the agent, closes its tmux pane and archives it on Remote Control. ${kept}`
  if (session.tmux_pane) return `This ends the agent and closes its tmux pane. ${kept}`
  if (session.source === 'codex' || session.source === 'codex_shared') return `This archives the thread in Codex, which ends it. ${kept}`
  return `This archives it on Remote Control, which ends the agent. ${kept}`
}

export function ArchiveDialog({ daemonId, session, ...rest }: DialogProps) {
  return (
    <SessionConfirm
      // recoverable: its history is kept, and it can be resumed
      weight="normal"
      title={`Archive ${session.name}?`}
      description={archiveEffect(session)}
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
