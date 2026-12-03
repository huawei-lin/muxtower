import { useCallback, useEffect, useState } from 'react'
import type { Session } from '@/lib/api/types'
import { useSendQueued } from '../api/use-terminal'

/** How long a queued message may still wait after "Send now" before it is said not to have gone in (a running
 *  command is moved to the background first, which takes a second or two). */
export const TAKE_MS = 6000

/** "Send now" for what waits in the agent's queue (`Session.queue`). `note` says what went wrong: refused (for a
 *  moment), or sent and still queued; only another press tries again. */
export function useSendNow(daemonId: string, sessionId: string, queue: Session['queue']) {
  const { mutate, reset, isPending, isSuccess, isError, error } = useSendQueued(daemonId, sessionId)
  const [late, setLate] = useState(false)
  const [taken, setTaken] = useState(false)
  // The queue was empty since it was sent: what waits from then on is another message, not this one still.
  if (isSuccess && !taken && queue === 'none') setTaken(true)
  useEffect(() => {
    if (!isSuccess && !isError) return
    const timer = setTimeout(() => (isError ? reset() : setLate(true)), TAKE_MS)
    return () => clearTimeout(timer)
  }, [isSuccess, isError, reset])
  const send = useCallback(() => {
    setLate(false)
    setTaken(false)
    mutate()
  }, [mutate])
  const waiting = isSuccess && !taken
  return {
    queue,
    sending: isPending || (waiting && !late),
    note: isError ? `Not sent now: ${error.message}` : waiting && late ? 'Still queued: the agent did not take it' : null,
    send,
  }
}
