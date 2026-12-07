import { useMutation, useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { check } from '@/lib/api/client'
import type { Session } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { useDismissedAlerts } from '@/lib/dismissed-alerts'
import { daemonKey } from '@/lib/query'

export function HeldInputControls({ daemonId, session }: { daemonId: string; session: Session }) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const resolve = useMutation({
    mutationFn: async ({ id, typeNow }: { id: string; typeNow: boolean }) => {
      const params = { path: { session_id: session.id, input_id: id } }
      check(
        typeNow
          ? await client!.POST('/v1/sessions/{session_id}/held-inputs/{input_id}/type-now', { params })
          : await client!.DELETE('/v1/sessions/{session_id}/held-inputs/{input_id}', { params }),
      )
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
  const ids = session.held_inputs ?? []
  const manual = session.manual_held_inputs ?? []
  const notice = `login-input:${daemonId}/${session.id}/${session.login_input_notice_id ?? ''}`
  const dismissed = useDismissedAlerts((s) => s.keys.includes(notice))
  const showNotice = session.login_input_notice_id && !dismissed
  if (!showNotice && !ids.length && !resolve.error) return null
  return (
    <div className={`${look.bar.bottom} flex shrink-0 flex-col gap-2 px-3 py-2`}>
      {showNotice ? (
        <Banner
          tone="info"
          action={
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Dismiss login notice"
              onClick={() => useDismissedAlerts.getState().dismiss(notice)}
            >
              <X aria-hidden />
            </Button>
          }
        >
          A message held during a login was not sent
        </Banner>
      ) : null}
      {ids.map((id, index) => (
        <div key={id} className="flex flex-wrap items-center gap-2">
          <p className={ink.hint}>
            {ids.length > 1 ? `Message ${index + 1} held for a dialog` : 'Message held for a dialog'}
            {manual.includes(id) ? ' · waiting for you' : null}
          </p>
          <Button
            size="sm"
            variant="outline"
            disabled={!client || session.offline || resolve.isPending || !session.pending || session.pending.login === true}
            onClick={() => resolve.mutate({ id, typeNow: true })}
          >
            Type it into the dialog now
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={!client || session.offline || resolve.isPending}
            onClick={() => resolve.mutate({ id, typeNow: false })}
          >
            Cancel
          </Button>
        </div>
      ))}
      {resolve.error ? <Banner tone="error">{resolve.error.message}</Banner> : null}
    </div>
  )
}
