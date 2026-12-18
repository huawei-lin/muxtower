import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import type { AskSideChat, SideChatThread } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { useSideChatStore } from '../store'

const SERVER_PENDING_POLL_MS = 1500

export const sideChatKey = (daemonId: string, sessionId: string, sessionKey: string) =>
  daemonKey(daemonId, 'session', sessionId, 'side-chat', sessionKey)

/** Persisted side-chat history for a session (`/v1/sessions/{session_id}/side-chat`). */
export function useSideChat(daemonId: string, sessionId: string, enabled: boolean, sessionKey: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: sideChatKey(daemonId, sessionId, sessionKey),
    enabled: enabled && client !== null,
    queryFn: async () =>
      unwrap(
        await client!.GET('/v1/sessions/{session_id}/side-chat', {
          params: { path: { session_id: sessionId }, query: { thread: sessionKey } },
        }),
      ),
    refetchInterval: (query) => {
      if (!query.state.data?.pending) return false
      if (sessionKey && useSideChatStore.getState().pendingByKey[sessionKey]) return false
      return SERVER_PENDING_POLL_MS
    },
  })
}

/** Sends a question (with optional selected excerpt) to the session's side chat. */
export function useAskSideChat(daemonId: string, sessionId: string, sessionKey: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    retry: false,
    onMutate: (body: AskSideChat) => ({
      requestId: useSideChatStore.getState().startPending(sessionKey, body),
    }),
    mutationFn: async (body: AskSideChat) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/side-chat', {
          params: { path: { session_id: sessionId }, query: { thread: sessionKey } },
          body,
        }),
      ),
    onSuccess: async (reply, _body, context) => {
      const queryKey = sideChatKey(daemonId, sessionId, sessionKey)
      await queryClient.cancelQueries({ queryKey })
      const next: SideChatThread = { session_id: sessionId, messages: reply.messages, pending: null }
      queryClient.setQueryData(queryKey, next)
      if (context) useSideChatStore.getState().finishPending(sessionKey, context.requestId)
    },
    onError: (error, body, context) => {
      if (context) {
        useSideChatStore.getState().failPending(sessionKey, context.requestId, body, error.message)
      }
    },
  })
}

/** Clears the session's persisted side-chat history to start a fresh thread. */
export function useClearSideChat(daemonId: string, sessionId: string, sessionKey: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    retry: false,
    mutationFn: async () => {
      unwrap(
        await client!.DELETE('/v1/sessions/{session_id}/side-chat', {
          params: { path: { session_id: sessionId }, query: { thread: sessionKey } },
        }),
      )
    },
    onSuccess: async () => {
      const queryKey = sideChatKey(daemonId, sessionId, sessionKey)
      await queryClient.cancelQueries({ queryKey })
      const empty: SideChatThread = { session_id: sessionId, messages: [], pending: null }
      queryClient.setQueryData(queryKey, empty)
      useSideChatStore.getState().clearFailed(sessionKey)
    },
  })
}
