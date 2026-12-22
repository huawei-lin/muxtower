import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { unwrap } from '@/lib/api/client'
import { numberings, threads } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** How many earlier items one read brings. */
export const OLDER = 200
/** A read that failed is not asked again for this long (every scroll near the top would ask). */
export const RETRY_MS = 5_000

interface Kept {
  /** Which conversation, under which numbering: of another, seqs say nothing. */
  of: string
  /** The latest items these were last joined to, and what came before them. */
  latest: ConversationItem[]
  older: ConversationItem[]
  /** Nothing comes before them. */
  start: boolean
}

/** What was read, by conversation: kept when its page is left and opened again, where the reading position saved
 *  for an open tab points into it. The last few conversations gone up into. */
const saved = new Map<string, Kept>()
const SAVED = 8

/** As the latest items move on, what they leave behind joins the older ones. Null: more came at once than the
 *  latest hold, so what lies between was never read and the older ones must not be shown as if next to them. */
function movedOn(kept: Kept, latest: ConversationItem[]): Kept | null {
  const first = latest[0]?.seq
  const was = kept.latest[0]?.seq
  if (first === undefined || was === undefined) return { ...kept, latest }
  if (first > kept.latest.at(-1)!.seq) return null
  const older = kept.older.filter((item) => item.seq < was).concat(kept.latest.filter((item) => item.seq < first))
  return { ...kept, latest, older }
}

/** The latest items (`useConversation`) with the earlier ones the reader has gone up to: `load` reads the part
 *  before the first shown, until the conversation's start. */
export function useOlderItems(daemonId: string, sessionId: string, latest: ConversationItem[] | undefined) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const at = `${daemonId}/${sessionId}`
  const of = `${at}/${threads.get(at) ?? ''}/${numberings.get(at) ?? ''}`
  const [state, setKept] = useState<Kept | null>(null)
  const [loading, setLoading] = useState<string | null>(null)
  // Joined while rendering, so no frame shows the latest moved on without what they left.
  let kept = state?.of === of ? state : (saved.get(of) ?? null)
  if (kept && latest && kept.latest !== latest) kept = movedOn(kept, latest)
  if (kept !== state) setKept(kept)
  useLayoutEffect(() => {
    saved.delete(of) // the last used last
    if (kept) saved.set(of, kept)
    if (saved.size > SAVED) saved.delete(saved.keys().next().value!)
  }, [kept, of])
  const older = kept?.older
  const items = useMemo(() => {
    const first = latest?.[0]?.seq
    if (!older?.length || first === undefined) return latest
    return older.filter((item) => item.seq < first).concat(latest!)
  }, [older, latest])

  const now = useRef({ of, latest, items, start: false })
  useLayoutEffect(() => {
    now.current = { of, latest, items, start: kept?.start === true }
  })
  const busy = useRef<string | null>(null)
  const failed = useRef({ of: '', at: 0 })
  const load = useCallback(async () => {
    const asked = now.current
    const before = asked.items?.[0]?.seq
    if (!client || before === undefined || asked.start || busy.current === asked.of) return
    if (failed.current.of === asked.of && Date.now() - failed.current.at < RETRY_MS) return
    busy.current = asked.of
    setLoading(asked.of)
    try {
      const said = unwrap(
        await client.GET('/v1/sessions/{session_id}/conversation', {
          params: { path: { session_id: sessionId }, query: { before, limit: OLDER } },
        }),
      )
      if (now.current.of !== asked.of) return
      if (`${at}/${said.thread ?? ''}/${said.numbering ?? ''}` !== asked.of) {
        // Numbered otherwise by now (the daemon restarted): the latest are read again first.
        failed.current = { of: asked.of, at: Date.now() }
        void queryClient.refetchQueries({ queryKey: daemonKey(daemonId, 'conversation', sessionId), exact: true })
        return
      }
      const found = said.items.filter((item) => item.seq < before)
      setKept((was) => {
        const base = was?.of === asked.of ? was : { of: asked.of, latest: now.current.latest!, older: [], start: false }
        return found.length ? { ...base, older: found.concat(base.older.filter((item) => item.seq >= before)) } : { ...base, start: true }
      })
    } catch {
      failed.current = { of: asked.of, at: Date.now() } // unreachable for now: asked again on a later scroll
    } finally {
      if (busy.current === asked.of) busy.current = null
      setLoading((was) => (was === asked.of ? null : was))
    }
  }, [client, queryClient, daemonId, sessionId, at])

  return { items, load, loading: loading === of }
}
