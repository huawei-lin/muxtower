import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { unwrap, type DaemonClient } from '@/lib/api/client'
import type { VendorMarks } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { useDaemonClient } from './use-daemon-client'

/** The one definition of a hub's vendor-logo query: every reader of the key (each agent mark, Settings, the
 *  first-visit prompt) takes it from here, so its options (staleTime, retryOnMount) are the same for every
 *  observer and none of them asks again on mount what another already has, or what an old hub refused. */
export function vendorMarksQuery(daemonId: string, client: DaemonClient | null) {
  return queryOptions({
    queryKey: daemonKey(daemonId, 'vendor-marks'),
    enabled: Boolean(daemonId && client),
    staleTime: 60_000,
    retry: false,
    // Scrolling mounts new rows even while an older or offline hub cannot answer.
    retryOnMount: false,
    refetchOnReconnect: true,
    queryFn: async (): Promise<VendorMarks> => unwrap(await client!.GET('/v1/runtimes/marks')),
  })
}

export function useVendorMarks(daemonId: string) {
  return useQuery(vendorMarksQuery(daemonId, useDaemonClient(daemonId)))
}

export function useSetVendorMarks(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const cache = useQueryClient()
  const { queryKey } = vendorMarksQuery(daemonId, client)
  return useMutation({
    mutationFn: async (enabled: boolean) => unwrap(await client!.PUT('/v1/runtimes/marks', { body: { enabled } })),
    onSuccess: async (data) => {
      await cache.cancelQueries({ queryKey })
      cache.setQueryData(queryKey, data)
    },
  })
}
