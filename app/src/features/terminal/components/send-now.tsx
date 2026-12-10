import { useId } from 'react'
import { Button } from '@/components/ui/button'
import { ToolbarChip, ToolbarPill } from '@/components/ui/composer-toolbar'
import { keepFocus } from '@/components/ui/gesture'
import { ink } from '@/components/ui/intents'
import type { useSendNow } from '../hooks/use-send-now'

type Now = ReturnType<typeof useSendNow>

/** What sending now does besides, said in full. */
export const CUTS_IN = 'Cuts in now: a reply being written stops; a running command moves to the background.'
const CLEAR_FIRST = 'Clear the terminal’s input box to send now.'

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
  if (now.queue === 'ready') return <p className={ink.meta}>{CUTS_IN}</p>
  if (now.queue === 'draft') return <p className={ink.meta}>{CLEAR_FIRST}</p>
  return null
}

/** Send now in the composer's toolbar, while a message is queued: "Send now". What it does besides is its
 *  accessible description, for a screen reader, and its tooltip (as the toolbar's other controls have); the
 *  owner dropped the 0.1.246 rule that the effect shows in its words. While text is typed in the terminal's
 *  input box: what to do first, in its place (`short`: a phone's room, "Queued"). */
export function SendNowChip({ now, short }: { now: Now; short: boolean }) {
  const described = useId()
  if (now.queue === 'draft')
    return (
      <ToolbarChip tone="muted" title={CLEAR_FIRST} aria-label={`A message is queued. ${CLEAR_FIRST}`}>
        <span className="min-w-0 truncate px-3">{short ? 'Queued' : 'Queued · clear the terminal input'}</span>
      </ToolbarChip>
    )
  if (now.queue !== 'ready') return null
  return (
    <>
      <ToolbarPill disabled={now.sending} aria-describedby={described} title={CUTS_IN} onPointerDown={keepFocus} onClick={now.send}>
        <span className="min-w-0 truncate">{now.sending ? 'Sending…' : 'Send now'}</span>
      </ToolbarPill>
      <span id={described} hidden>
        {CUTS_IN}
      </span>
    </>
  )
}
