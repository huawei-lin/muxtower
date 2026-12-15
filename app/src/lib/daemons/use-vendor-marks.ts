import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { daemonKey } from '@/lib/query'
import { useDaemonClient } from './use-daemon-client'

export function useVendorMarks(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'vendor-marks'),
    enabled: Boolean(daemonId && client),
    staleTime: 60_000,
    retry: false,
    // Scrolling mounts new rows even while an older or offline hub cannot answer.
    retryOnMount: false,
    refetchOnReconnect: true,
    queryFn: async () => unwrap(await client!.GET('/v1/runtimes/marks')),
  })
}

export function useSetVendorMarks(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const cache = useQueryClient()
  const queryKey = daemonKey(daemonId, 'vendor-marks')
  return useMutation({
    mutationFn: async (enabled: boolean) => unwrap(await client!.PUT('/v1/runtimes/marks', { body: { enabled } })),
    onSuccess: async (data) => {
      await cache.cancelQueries({ queryKey })
      cache.setQueryData(queryKey, data)
    },
  })
}
