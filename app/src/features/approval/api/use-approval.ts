import { useMutation, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** `expected`: the request the owner sees (`PendingAction.request_id`): answered only while it still waits (else 409). */
export function useApprove(daemonId: string, sessionId: string, expected?: string | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (option?: string) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: option ?? null, expected: expected ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

/** Answers every question of a multiple-choice prompt at once: the labels picked for each, in order. */
export function useAnswer(daemonId: string, sessionId: string, expected?: string | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (answers: string[][]) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: null, answers, expected: expected ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

export function useDeny(daemonId: string, sessionId: string, expected?: string | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/deny', {
          params: { path: { session_id: sessionId } },
          body: { expected: expected ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

/** Try again on a session whose last turn failed: the next task held for it goes. `task_id` null: none is held. */
export function useRetry(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await client!.POST('/v1/sessions/{session_id}/retry', { params: { path: { session_id: sessionId } } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}
