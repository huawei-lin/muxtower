import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { unwrap } from '@/lib/api/client'
import { caughtUp, numberings, otherThread, threads } from '@/lib/api/conversation'
import { resubscribe, useStreamStatus, useStreamSubscription } from '@/lib/api/streams'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { ranCommands } from '@/lib/outbox'
import { daemonKey } from '@/lib/query'

/** How many of the latest items are read over HTTP. */
const LATEST = 200
/** How often an open conversation asks the daemon for anything newer than it has, while the stream is open
 *  and the page shown: a backstop (the daemon sends a subscription it could not take at first once it can,
 *  and the app subscribes again on an error frame naming it), so a stream that stopped carrying it all the
 *  same is caught up within this long. */
export const CHECK_MS = 60_000

/** A session's structured conversation: the latest items over HTTP, then kept live by the stream
 *  (polled while the stream is down). It always comes to agree with the daemon, with nothing done: read
 *  again on opening and when the stream opens again (`streams.ts`), each time in place of what was shown
 *  (`caughtUp`: what lies between may never have come). And a stream can stay open without carrying it: a
 *  subscription sent again on reconnecting that the daemon could not take (just after it restarted it may
 *  not know the session yet; an older daemon then never sends it). So every `CHECK_MS`, and when the
 *  session turns `idle` (a turn that ended has items to show), it asks the daemon for one item newer than
 *  the newest shown; if there is one, the stream fell behind: it subscribes again (what opening the view
 *  again does) and reads the latest again. So too when the agent started another conversation (its `thread`: Claude
 *  Code's /clear), which is then shown in place of all: the seqs of two say nothing of their order. */
export function useConversation(daemonId: string, sessionId: string, enabled: boolean, idle = false) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const status = useStreamStatus((s) => s.status[daemonId])
  const key = daemonKey(daemonId, 'conversation', sessionId)
  useStreamSubscription(daemonId, enabled ? { type: 'subscribe', topic: 'conversation', session_id: sessionId, history: 0 } : null)
  const query = useQuery<ConversationItem[]>({
    queryKey: key,
    enabled: enabled && client !== null,
    staleTime: Infinity,
    gcTime: 60 * 60_000, // going back to a session shows its conversation at once, as it last was,
    refetchOnMount: 'always', // then as it is: its stream was not subscribed meanwhile
    refetchInterval: status === 'open' ? false : status === 'blocked' ? 60_000 : 4000,
    queryFn: async () => {
      const asked = Date.now()
      const { items, thread, numbering } = unwrap(
        await client!.GET('/v1/sessions/{session_id}/conversation', {
          params: { path: { session_id: sessionId }, query: { limit: LATEST } },
        }),
      )
      const before = threads.get(`${daemonId}/${sessionId}`)
      threads.set(`${daemonId}/${sessionId}`, thread ?? null)
      numberings.set(`${daemonId}/${sessionId}`, numbering ?? null)
      if (!otherThread(before, thread)) return caughtUp(queryClient.getQueryData<ConversationItem[]>(key), items)
      ranCommands(`${daemonId}/${sessionId}`, thread!, asked)
      return items
    },
  })

  // Also after a read that failed (the hub just restarted): what is shown is still checked.
  const ready = enabled && client !== null && status === 'open' && query.data !== undefined
  const check = useRef<() => void>(() => {})
  useEffect(() => {
    if (!ready) return
    const queryKey = daemonKey(daemonId, 'conversation', sessionId)
    let stopped = false
    const run = async () => {
      if (globalThis.document?.visibilityState === 'hidden') return
      const last = queryClient.getQueryData<ConversationItem[]>(queryKey)?.at(-1)?.seq
      if (last === undefined) return
      try {
        const asked = Date.now()
        const { items, thread } = unwrap(
          await client!.GET('/v1/sessions/{session_id}/conversation', {
            params: { path: { session_id: sessionId }, query: { after: last, limit: 1 } },
          }),
        )
        const another = otherThread(threads.get(`${daemonId}/${sessionId}`), thread)
        if (stopped || (!another && !items.some((item) => item.seq > last))) return
        if (another) ranCommands(`${daemonId}/${sessionId}`, thread!, asked)
        resubscribe(daemonId, { type: 'subscribe', topic: 'conversation', session_id: sessionId, history: 0 })
        void queryClient.refetchQueries({ queryKey, exact: true })
      } catch {
        // Unreachable for now: the next check, or the stream, says more.
      }
    }
    check.current = () => void run()
    const timer = setInterval(() => void run(), CHECK_MS)
    return () => {
      stopped = true
      check.current = () => {}
      clearInterval(timer)
    }
  }, [ready, daemonId, sessionId, client, queryClient])
  // A turn that ended: checked at once (not on every change of state).
  useEffect(() => {
    if (idle && ready) check.current()
  }, [idle, ready])
  return query
}

/** An earlier part of a conversation, from the item `seq` on (a search led there and the latest items do
 *  not reach it). */
export function useConversationFrom(daemonId: string, sessionId: string, seq: number | null) {
  const client = useDaemonClient(daemonId)
  return useQuery<ConversationItem[]>({
    queryKey: daemonKey(daemonId, 'conversation-from', sessionId, seq),
    enabled: seq !== null && client !== null,
    staleTime: 60_000,
    queryFn: async () =>
      unwrap(
        await client!.GET('/v1/sessions/{session_id}/conversation', {
          params: { path: { session_id: sessionId }, query: { around: seq ?? 0, limit: 60 } },
        }),
      ).items,
  })
}
