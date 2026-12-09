import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import type { AskSideChat, SideChatThread } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

export const sideChatKey = (daemonId: string, sessionId: string) => daemonKey(daemonId, 'session', sessionId, 'side-chat')

/** Persisted side-chat history for a session (`/v1/sessions/{session_id}/side-chat`). */
export function useSideChat(daemonId: string, sessionId: string, enabled: boolean) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: sideChatKey(daemonId, sessionId),
    enabled: enabled && client !== null,
    queryFn: async () => unwrap(await client!.GET('/v1/sessions/{session_id}/side-chat', { params: { path: { session_id: sessionId } } })),
  })
}

/** Sends a question (with optional selected excerpt) to the session's side chat. */
export function useAskSideChat(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: AskSideChat) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/side-chat', {
          params: { path: { session_id: sessionId } },
          body,
        }),
      ),
    onSuccess: (reply) => {
      const next: SideChatThread = { session_id: sessionId, messages: reply.messages }
      queryClient.setQueryData(sideChatKey(daemonId, sessionId), next)
    },
  })
}

/** Clears the session's persisted side-chat history to start a fresh thread. */
export function useClearSideChat(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      unwrap(await client!.DELETE('/v1/sessions/{session_id}/side-chat', { params: { path: { session_id: sessionId } } }))
    },
    onSuccess: () => {
      const empty: SideChatThread = { session_id: sessionId, messages: [] }
      queryClient.setQueryData(sideChatKey(daemonId, sessionId), empty)
    },
  })
}
