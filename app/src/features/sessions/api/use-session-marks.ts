import { type QueryClient, useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { check, createDaemonClient } from '@/lib/api/client'
import { listingFrom } from '@/lib/api/listing'
import type { NotifyLevel, Session } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'

/** The owner's marks on a session (read, hidden, pinned, which pushes it sends, auto-read) live on its daemon, so every device agrees. These
 *  mutations take any daemon (one call can mark a whole list) and show the change in the cached list at
 *  once; other devices hear it through the daemon's stream. */

function clientOf(daemonId: string) {
  const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === daemonId)
  return daemon?.token && !daemon.rejected ? createDaemonClient({ url: daemon.url, token: daemon.token }) : null
}

function usePatch() {
  const queryClient = useQueryClient()
  return (daemonId: string, sessionId: string, patch: Partial<Session> | ((session: Session) => Partial<Session>)) =>
    queryClient.setQueryData<Session[]>(daemonKey(daemonId, 'sessions'), (list) =>
      list?.map((s) => (s.id === sessionId ? { ...s, ...(typeof patch === 'function' ? patch(s) : patch) } : s)),
    )
}

export interface MarkRead {
  daemonId: string
  sessionId: string
  /** False: unread, to come back to. */
  read: boolean
}

/** Marking read, as a request and its change to the cached list (only when it changes something: it is
 *  sent every half minute while a session is open). */
function markRead(queryClient: QueryClient) {
  return {
    mutationFn: async ({ daemonId, sessionId, read }: MarkRead) => {
      const client = clientOf(daemonId)
      if (client)
        check(await client.POST('/v1/sessions/{session_id}/read', { params: { path: { session_id: sessionId } }, body: { read } }))
    },
    onMutate: ({ daemonId, sessionId, read }: MarkRead) => {
      const list = queryClient.getQueryData<Session[]>(daemonKey(daemonId, 'sessions'))
      if (list?.some((s) => s.id === sessionId && s.unread === read))
        queryClient.setQueryData<Session[]>(daemonKey(daemonId, 'sessions'), (all) =>
          all?.map((s) => (s.id === sessionId ? { ...s, unread: !read } : s)),
        )
    },
  }
}

export function useMarkRead() {
  const queryClient = useQueryClient()
  return useMutation(markRead(queryClient))
}

/** `useMarkRead`'s mutate without following the request's state: the session page, which marks itself
 *  read as it opens and every half minute, is not drawn again as each request starts and ends (twice per
 *  session opened, while its views are still coming in). */
export function useSendRead(): (mark: MarkRead) => void {
  const queryClient = useQueryClient()
  return useCallback(
    (mark: MarkRead) =>
      void queryClient
        .getMutationCache()
        .build(queryClient, markRead(queryClient))
        .execute(mark)
        .catch(() => {}),
    [queryClient],
  )
}

export interface HideSession {
  daemonId: string
  sessionId: string
  hidden: boolean
}

export function useHideSession() {
  const patch = usePatch()
  return useMutation({
    mutationFn: async ({ daemonId, sessionId, hidden }: HideSession) => {
      const client = clientOf(daemonId)
      if (client)
        check(await client.POST('/v1/sessions/{session_id}/hide', { params: { path: { session_id: sessionId } }, body: { hidden } }))
    },
    onMutate: ({ daemonId, sessionId, hidden }) => patch(daemonId, sessionId, (s) => ({ hidden, listing: listingFrom({ ...s, hidden }) })),
  })
}

export interface PinSession {
  daemonId: string
  sessionId: string
  pinned: boolean
}

export function usePinSession() {
  const patch = usePatch()
  return useMutation({
    mutationFn: async ({ daemonId, sessionId, pinned }: PinSession) => {
      const client = clientOf(daemonId)
      if (client)
        check(await client.POST('/v1/sessions/{session_id}/pin', { params: { path: { session_id: sessionId } }, body: { pinned } }))
    },
    onMutate: ({ daemonId, sessionId, pinned }) => patch(daemonId, sessionId, { pinned }),
  })
}

export interface SessionNotify {
  daemonId: string
  sessionId: string
  level: NotifyLevel
}

export function useSessionNotify() {
  const patch = usePatch()
  return useMutation({
    mutationFn: async ({ daemonId, sessionId, level }: SessionNotify) => {
      const client = clientOf(daemonId)
      if (client)
        check(await client.PUT('/v1/sessions/{session_id}/notify', { params: { path: { session_id: sessionId } }, body: { level } }))
    },
    onMutate: ({ daemonId, sessionId, level }) => patch(daemonId, sessionId, { notify: level }),
  })
}

export interface SessionAutoRead {
  daemonId: string
  sessionId: string
  /** Its finished turns marked read as they end (a chatty worker); what needs the owner still shows. */
  autoRead: boolean
}

export function useSessionAutoRead() {
  const patch = usePatch()
  return useMutation({
    mutationFn: async ({ daemonId, sessionId, autoRead }: SessionAutoRead) => {
      const client = clientOf(daemonId)
      if (client)
        check(
          await client.PUT('/v1/sessions/{session_id}/auto-read', {
            params: { path: { session_id: sessionId } },
            body: { auto_read: autoRead },
          }),
        )
    },
    // On, its finished turns no longer count as unread (marked unread by hand comes back from the daemon).
    onMutate: ({ daemonId, sessionId, autoRead }) =>
      patch(daemonId, sessionId, autoRead ? { auto_read: true, unread: false } : { auto_read: false }),
  })
}
