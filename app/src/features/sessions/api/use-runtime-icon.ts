import { useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** A runtime's mark (`RuntimeInfo.icon`, `Session.runtime_icon`) as a blob: URL to draw, fetched with the
 *  daemon's token (a CSS mask could not send it). Named by its content, so asked once per page, and its URL
 *  made once and kept for the page's life: a page holds a handful of marks, and every row shares the one URL. */
export function useRuntimeIcon(daemonId: string | undefined, iconId: string | null | undefined) {
  const client = useDaemonClient(daemonId ?? '')
  return useQuery<string>({
    queryKey: daemonKey(daemonId ?? '', 'runtime-icon', iconId),
    enabled: Boolean(daemonId && iconId) && client !== null,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async () => {
      const blob = unwrap(
        await client!.GET('/v1/runtimes/icons/{icon_id}', { params: { path: { icon_id: iconId! } }, parseAs: 'blob' }),
      ) as Blob
      return URL.createObjectURL(blob)
    },
  })
}
