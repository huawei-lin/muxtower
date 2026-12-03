import { useCallback, useEffect, useState } from 'react'
import { useSendQueued } from '../api/use-terminal'

/** How long a queued message may still wait after "Send now" before it is said not to have gone in (a running
 *  command is moved to the background first, which takes a second or two). */
export const TAKE_MS = 6000

/** "Send now" for what waits in the agent's queue. `offered` (`Session.can_send_now`): something waits, and can be
 *  sent in. `note` says what went wrong: refused (for a moment), or sent and still queued; only another press
 *  tries again. */
export function useSendNow(daemonId: string, sessionId: string, offered: boolean) {
  const { mutate, reset, isPending, isSuccess, isError, error } = useSendQueued(daemonId, sessionId)
  const [late, setLate] = useState(false)
  // Gone from the queue: done with. What waits from now on is another message.
  useEffect(() => {
    if (offered || !isSuccess) return
    setLate(false)
    reset()
  }, [offered, isSuccess, reset])
  useEffect(() => {
    if (!isSuccess && !isError) return
    const timer = setTimeout(() => (isError ? reset() : setLate(true)), TAKE_MS)
    return () => clearTimeout(timer)
  }, [isSuccess, isError, reset])
  const send = useCallback(() => {
    setLate(false)
    mutate()
  }, [mutate])
  return {
    offered,
    sending: isPending || (isSuccess && !late),
    note: isError ? `Not sent now: ${error.message}` : isSuccess && late && offered ? 'Still queued: the agent did not take it' : null,
    send,
  }
}
