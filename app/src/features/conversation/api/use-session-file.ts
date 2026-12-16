import { useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** A local file linked in a session's conversation (`GET /v1/sessions/{session_id}/file?path=...`), fetched
 *  with the daemon's token from the machine the session runs on (proxied over the node link when remote).
 *  Keyed by `openId` so explicitly closing and reopening fetches fresh disk content, while staying open across
 *  session/tab switches reuses the cached blob with no reload flash or focus-triggered refetch. */
export function useSessionFile(daemonId: string, sessionId: string, path: string | null, openId = 0) {
  const client = useDaemonClient(daemonId)
  return useQuery<Blob>({
    queryKey: daemonKey(daemonId, 'session-file', sessionId, path, openId),
    enabled: client !== null && path !== null,
    staleTime: Infinity,
    gcTime: 10 * 60_000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
    queryFn: async () =>
      unwrap(
        await client!.GET('/v1/sessions/{session_id}/file', {
          params: { path: { session_id: sessionId }, query: { path: path! } },
          parseAs: 'blob',
        }),
      ),
  })
}
