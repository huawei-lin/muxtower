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

/** An answer to a multiple-choice prompt: the labels picked for each question, in order, and the owner's own words
 *  for those answered so (`typed`, null for the others; none at all: not sent, as an older daemon knows it not). */
export interface Answer {
  answers: string[][]
  typed?: (string | null)[]
}

/** Answers every question of a multiple-choice prompt at once. */
export function useAnswer(daemonId: string, sessionId: string, expected?: string | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ answers, typed }: Answer) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: null, answers, ...(typed ? { typed } : {}), expected: expected ?? null },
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

/** Try again on a session whose last turn failed: the first thing held for it goes. `held` false: nothing is. */
export function useRetry(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await client!.POST('/v1/sessions/{session_id}/retry', { params: { path: { session_id: sessionId } } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}
