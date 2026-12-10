import { X } from 'lucide-react'
import { useId } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ToolbarChip, ToolbarPill } from '@/components/ui/composer-toolbar'
import { keepFocus } from '@/components/ui/gesture'
import { ink } from '@/components/ui/intents'
import { useFirstUseTip } from '@/lib/use-first-use-tip'
import type { useSendNow } from '../hooks/use-send-now'

type Now = ReturnType<typeof useSendNow>

/** What sending now does besides, said in full. */
const EFFECT = 'a reply being written stops; a running command moves to the background.'
export const CUTS_IN = `Cuts in now: ${EFFECT}`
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

/** Send now in the composer's toolbar, while a message is queued. Its side effect is in its words where
 *  there is room ("Send now · interrupts", the 0.1.246 rule: seen without hovering); on a phone (`short`)
 *  "Send now", the effect said to a screen reader and once in a tip (`SendNowTip`). While text is typed in the
 *  terminal's input box: what to do first, in its place. */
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
        <span className="min-w-0 truncate">{now.sending ? 'Sending…' : short ? 'Send now' : 'Send now · interrupts'}</span>
      </ToolbarPill>
      <span id={described} hidden>
        {CUTS_IN}
      </span>
    </>
  )
}

/** On a phone, the first time Send now shows: what it does besides, once. */
export function SendNowTip({ now, short }: { now: Now; short: boolean }) {
  const [shown, dismiss] = useFirstUseTip('send-now')
  if (!short || !shown || now.queue !== 'ready') return null
  return (
    <Banner
      tone="info"
      aligned
      action={
        <Button variant="ghost" size="icon-sm" aria-label="Got it" onClick={dismiss}>
          <X />
        </Button>
      }
    >
      <span className="min-w-0 flex-1">Send now cuts in: {EFFECT}</span>
    </Banner>
  )
}
