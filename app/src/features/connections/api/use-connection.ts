import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, check, createDaemonClient, unwrap, type DaemonConnection } from '@/lib/api/client'
import type { ConnectionPath } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'

type Reader = DaemonConnection & { id: string }

/** No answer for this long is none: a path just closed may take a request and never answer it. */
const ANSWER_MS = 10_000
/** How often it is read while the daemon turns Funnel off. */
const RUNNING_MS = 1_000

/**
 * How this device's requests reach one daemon, as the daemon sees them; null: a daemon from before it (404). The one
 * factory for this resource. Not part of `/v1/me`: the daemon may wait for Tailscale's command to answer it.
 */
export const connectionQuery = (daemon: Reader, enabled = true) =>
  queryOptions({
    enabled,
    // Its address too: paired again at another one, the same daemon is reached another way.
    queryKey: daemonKey(daemon.id, 'connection', daemon.url),
    queryFn: async ({ signal }): Promise<ConnectionPath | null> => {
      const late = new AbortController()
      const timer = setTimeout(() => late.abort(new Error('no answer')), ANSWER_MS)
      const stop = () => late.abort(signal.reason)
      signal.addEventListener('abort', stop)
      try {
        return unwrap(await createDaemonClient(daemon).GET('/v1/connection', { signal: late.signal }))
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      } finally {
        clearTimeout(timer)
        signal.removeEventListener('abort', stop)
      }
    },
    refetchInterval: (query) => (query.state.data?.turn_off.state === 'running' ? RUNNING_MS : false),
    staleTime: 30_000,
    retry: false,
  })

export function useConnection(daemon: Reader & { rejected?: boolean }) {
  return useQuery(connectionQuery(daemon, !!daemon.token && !daemon.rejected))
}

/** Asks the daemon to turn Tailscale Funnel off at `url` (its `funnel_url`). It answers before it runs: only reading
 *  the path again says it is off. */
export function useFunnelOff(daemon: Reader) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (url: string) => check(await createDaemonClient(daemon).POST('/v1/connection/funnel/off', { body: { url } })),
    // Not waited for: the path it is read over may be the one closing.
    onSettled: () => void client.invalidateQueries({ queryKey: connectionQuery(daemon).queryKey }),
  })
}
