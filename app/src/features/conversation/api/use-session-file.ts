import { useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** A local file linked in a session's conversation (`GET /v1/sessions/{session_id}/file?path=...`), fetched
 *  with the daemon's token from the machine the session runs on (proxied over the node link when remote).
 *  Fetched fresh each time the dialog opens (`gcTime: 0`, `refetchOnMount: 'always'`), but never refetched in
 *  the background while open so interactive previews (HTML slides, video, audio, PDF, zoom) keep their state
 *  when focus moves between an iframe and the dialog chrome or across windows. */
export function useSessionFile(daemonId: string, sessionId: string, path: string | null) {
  const client = useDaemonClient(daemonId)
  return useQuery<Blob>({
    queryKey: daemonKey(daemonId, 'session-file', sessionId, path),
    enabled: client !== null && path !== null,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnMount: 'always',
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
