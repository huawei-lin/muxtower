import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ENABLED_SETTING, planUsageKey } from '@/features/plan-usage/api/use-plan-usage'
import { unwrap } from '@/lib/api/client'
import type { MachineSettings } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** What other features read that a setting changes: their queries' keys, read again after a change of it. */
const FOLLOWS: Record<string, (daemonId: string) => (readonly unknown[])[]> = {
  [ENABLED_SETTING]: (id) => [planUsageKey(id)],
  'launch.mode': (id) => [daemonKey(id, 'runtimes'), daemonKey(id, 'nodes')],
  'sessions.default_cwd': (id) => [daemonKey(id, 'me'), daemonKey(id, 'nodes')],
}

/** A machine's feature settings: the daemon's own, or (`node`) a node's, which its hub asks over the link. */
export function useMachineSettings(daemonId: string, node?: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'settings', node ?? ''),
    enabled: client !== null,
    queryFn: async () => unwrap(await client!.GET('/v1/settings', { params: { query: { node: node ?? null } } })),
    retry: false,
  })
}

/** Changes some (null: back to the default); the page shows what the daemon answers. */
export function useChangeSettings(daemonId: string, node?: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (values: Record<string, unknown>) =>
      unwrap(await client!.PATCH('/v1/settings', { params: { query: { node: node ?? null } }, body: { values } })),
    onSuccess: (data: MachineSettings) => {
      queryClient.setQueryData(daemonKey(daemonId, 'settings', node ?? ''), data)
      // What other features read from the settings (a trigger's start mode) follows.
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'settings'), predicate: (q) => q.queryKey[3] !== (node ?? '') })
    },
    // What a change shows elsewhere is read again, whether it went through or not (the page shows what the hub kept).
    onSettled: (_data, _error, values) => {
      for (const key of Object.keys(values))
        for (const queryKey of FOLLOWS[key]?.(daemonId) ?? []) void queryClient.invalidateQueries({ queryKey })
    },
  })
}
