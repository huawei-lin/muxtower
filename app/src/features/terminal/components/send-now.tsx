import { Button } from '@/components/ui/button'
import { keepFocus } from '@/components/ui/gesture'
import type { useSendNow } from '../hooks/use-send-now'

/** Sends what waits in the agent's queue in at once (`useSendNow`); nothing while nothing can be. */
export function SendNowButton({ now }: { now: ReturnType<typeof useSendNow> }) {
  if (!now.offered) return null
  return (
    <Button
      size="xs"
      variant="ghost"
      disabled={now.sending}
      title="Sends everything queued now: a reply being written stops there, a running command goes on in the background"
      onPointerDown={keepFocus}
      onClick={now.send}
    >
      {now.sending ? 'Sending…' : 'Send now'}
    </Button>
  )
}
