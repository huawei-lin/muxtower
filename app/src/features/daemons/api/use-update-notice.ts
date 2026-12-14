import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { UpdateNotice, UpdateState } from '@/lib/api/types'
import { usePairedDaemons } from '@/lib/daemons/store'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

const CHECK_MS = 30 * 60_000 // the daemon asks PyPI once a day: half an hour is plenty

/** Whether a newer muxtower is worth mentioning for this daemon (null: nothing to say). A daemon too old to
 *  know answers an error: nothing is shown. */
export function useUpdateNotice(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'update'),
    enabled: client !== null,
    retry: false,
    refetchInterval: CHECK_MS,
    queryFn: async (): Promise<UpdateState> => unwrap(await client!.GET('/v1/update')),
    select: (state) => state.notice ?? null,
  })
}

/** Hides it on every device for 7 days (or until a newer important release), at once here. */
export function useDismissUpdate(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await client!.POST('/v1/update/dismiss')),
    onSuccess: (state) => queryClient.setQueryData(daemonKey(daemonId, 'update'), state),
  })
}

/** The first daemon of this device's own with something to say: the Settings entry's small dot. */
export function useAnyUpdateNotice(): { name: string; notice: UpdateNotice } | null {
  const daemons = usePairedDaemons().filter((d) => !d.via)
  return useQueries({
    queries: daemons.map((d) => ({
      queryKey: daemonKey(d.id, 'update'),
      retry: false,
      refetchInterval: CHECK_MS,
      queryFn: async (): Promise<UpdateState> => unwrap(await createDaemonClient(d).GET('/v1/update')),
    })),
    combine: (results) => {
      const i = results.findIndex((r) => r.data?.notice)
      return i < 0 ? null : { name: daemons[i]!.name, notice: results[i]!.data!.notice! }
    },
  })
}
