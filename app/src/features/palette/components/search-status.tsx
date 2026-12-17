import { useQuery } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import { ink } from '@/components/ui/intents'
import type { components } from '@/lib/api/schema'
import { useDaemon } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'

type IndexStatus = components['schemas']['IndexStatus']

const STATE: Record<IndexStatus['state'], string> = { off: 'Off', indexing: 'Indexing…', caught_up: 'Caught up' }
const mb = (bytes: number) => `${(bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0)} MB`
const said = (s: IndexStatus | null | undefined) =>
  s ? (s.state === 'off' ? STATE.off : `${STATE[s.state]} · ${mb(s.size_bytes)}`) : 'Offline'

/** Under Search in a hub's settings: how far the picked machine's index got (`node`, else the hub's own),
 *  as one status line. Which machine is the settings' picker's to say. */
export function SearchStatus({ daemonId, node }: { daemonId: string; node?: string }) {
  const daemon = useDaemon(daemonId)
  const status = useQuery({
    queryKey: daemonKey(daemonId, 'search-status'),
    enabled: !!daemon,
    retry: false,
    refetchInterval: 10_000,
    queryFn: async () => unwrap(await createDaemonClient(daemon!).GET('/v1/search/status')),
  })
  const data = status.data
  if (!data) return null
  const shown = node ? (data.nodes ?? []).find((n) => n.node === node)?.status : data.here
  return (
    <p role="status" aria-label="Search index" className={`${ink.meta} px-1`}>
      Index{node ? ` on ${node}` : ''}: {said(shown)}
    </p>
  )
}
