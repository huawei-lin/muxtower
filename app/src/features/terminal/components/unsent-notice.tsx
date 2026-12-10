import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CornerDownLeft, X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import { check } from '@/lib/api/client'
import type { Session } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** The owner's message sits in the agent's input box, typed but not sent (the daemon's `unsent`: its Enter was not
 *  taken, nor one more): said so over the message box. Send presses Enter alone, once the daemon has read the box
 *  again and found that message there; × leaves it in the box. Gone when the box changes. */
export function UnsentNotice({ daemonId, session, writable = true }: { daemonId: string; session: Session; writable?: boolean }) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const unsent = session.unsent
  const resolve = useMutation({
    mutationFn: async ({ id, send }: { id: string; send: boolean }) => {
      const params = { path: { session_id: session.id, unsent_id: id } }
      check(
        send
          ? await client!.POST('/v1/sessions/{session_id}/unsent/{unsent_id}/send', { params })
          : await client!.DELETE('/v1/sessions/{session_id}/unsent/{unsent_id}', { params }),
      )
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
  if (!unsent) return null
  const disabled = !client || session.offline || resolve.isPending
  return (
    <Banner
      tone="warning"
      aligned
      data-unsent
      action={
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label="Leave it in the input box"
          disabled={disabled}
          onClick={() => resolve.mutate({ id: unsent.id, send: false })}
        >
          <X aria-hidden />
        </Button>
      }
    >
      <span className="min-w-0 flex-1">
        Typed but not sent: your message is still in the agent’s input box.
        {resolve.error ? <span className={`block ${ink.quiet}`}>{resolve.error.message}</span> : null}
      </span>
      {writable ? (
        <Button
          size="xs"
          variant="ghost"
          className="h-auto px-0"
          disabled={disabled}
          onClick={() => resolve.mutate({ id: unsent.id, send: true })}
        >
          <CornerDownLeft aria-hidden /> Send
        </Button>
      ) : null}
    </Banner>
  )
}
