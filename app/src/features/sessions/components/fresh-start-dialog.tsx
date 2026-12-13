import { Eraser } from 'lucide-react'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { ink, look } from '@/components/ui/intents'
import { Loading, Skeleton } from '@/components/ui/skeleton'
import type { Session } from '@/lib/api/types'
import { useFreshStart, useFreshStartPreview } from '../api/use-session-mutations'

/** Fresh start, asked first: the session's conversation cleared by its runtime's own command, then the words
 *  shown here typed as its new conversation's first message (the daemon's, as it will send them), or why it
 *  cannot start fresh now, the action off. Never done by itself. */
export function FreshStartDialog({ daemonId, session, onClose }: { daemonId: string; session: Session; onClose: () => void }) {
  const preview = useFreshStartPreview(daemonId, session.id)
  const start = useFreshStart(daemonId, session.id)
  return (
    <ConfirmDialog
      weight="normal"
      title={`Start ${session.name} fresh?`}
      description="Its conversation is cleared, then it is told this as its first message. The earlier conversation stays on disk."
      action={
        <>
          <Eraser /> Start fresh
        </>
      }
      disabled={!preview.isSuccess}
      progress={start}
      onConfirm={() => start.mutate(undefined, { onSuccess: onClose })}
      onCancel={onClose}
    >
      {preview.isPending ? (
        <Loading label="Wording its handover…">
          <Skeleton shape="block" />
        </Loading>
      ) : preview.isError ? (
        <p role="status" className={ink.hint}>
          Not now: {preview.error.message}
        </p>
      ) : (
        <p className={`${look.output} p-2 whitespace-pre-wrap`}>{preview.data.message}</p>
      )}
    </ConfirmDialog>
  )
}
