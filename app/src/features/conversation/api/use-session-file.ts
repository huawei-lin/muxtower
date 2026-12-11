import { useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** A local file linked in a session's conversation (`GET /v1/sessions/{session_id}/file?path=...`), fetched
 *  with the daemon's token from the machine the session runs on (proxied over the node link when remote).
 *  Always re-fetched on open so edits made by the agent show up immediately. */
export function useSessionFile(daemonId: string, sessionId: string, path: string | null) {
  const client = useDaemonClient(daemonId)
  return useQuery<Blob>({
    queryKey: daemonKey(daemonId, 'session-file', sessionId, path),
    enabled: client !== null && path !== null,
    staleTime: 0,
    gcTime: 60_000,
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
