import { Button } from '@/components/ui/button'
import { keepFocus } from '@/components/ui/gesture'
import { ink } from '@/components/ui/intents'
import type { useSendNow } from '../hooks/use-send-now'

type Now = ReturnType<typeof useSendNow>

/** Sends what waits in the agent's queue in at once (`useSendNow`); nothing while nothing can be. */
export function SendNowButton({ now }: { now: Now }) {
  if (now.queue !== 'ready') return null
  return (
    <Button size="xs" variant="ghost" disabled={now.sending} onPointerDown={keepFocus} onClick={now.send}>
      {now.sending ? 'Sending…' : 'Send now'}
    </Button>
  )
}

/** The line under it, said in full (a phone shows no tooltip): what sending now does besides; in the button's
 *  place, what must be cleared first. */
export function SendNowLine({ now }: { now: Now }) {
  if (now.queue === 'ready')
    return <p className={ink.meta}>Cuts in now: a reply being written stops; a running command moves to the background.</p>
  if (now.queue === 'draft') return <p className={ink.meta}>Clear the terminal’s input box to send now.</p>
  return null
}
