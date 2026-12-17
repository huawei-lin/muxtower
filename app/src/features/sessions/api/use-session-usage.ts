import { useQuery } from '@tanstack/react-query'
import { ApiError, unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** A session's token usage and context (GET /v1/sessions/{id}/usage), its days counted in `zone`: read when
 *  its view opens, and every minute while it stays open. A 404 (its agent has no usage reader) or a 409 (its
 *  computer is away) is an answer, not tried again. */
export function useSessionUsage(daemonId: string, sessionId: string, zone: string, enabled = true) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'usage', sessionId, zone),
    queryFn: async () =>
      unwrap(await client!.GET('/v1/sessions/{session_id}/usage', { params: { path: { session_id: sessionId }, query: { tz: zone } } })),
    enabled: Boolean(client) && enabled,
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    refetchInterval: 60_000,
  })
}

/** What a failed read means for the view: no reader for its agent, its computer away, or something else. */
export function usageProblem(error: unknown): 'none' | 'offline' | 'error' {
  if (error instanceof ApiError && error.status === 404) return 'none'
  if (error instanceof ApiError && error.status === 409) return 'offline'
  return 'error'
}
