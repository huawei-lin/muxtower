import { useQuery } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { PlanUsage } from '@/lib/api/types'
import { usePairedDaemons } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'

/** The daemon that keeps it: the first one this device talks to (the hub, which the machines report to). */
function useKeeper() {
  return usePairedDaemons()[0] ?? null
}

/** Its query's key, for one daemon: a change of `ENABLED_SETTING` reads it again (`useChangeSettings`). */
export const planUsageKey = (id: string) => daemonKey(id, 'plan-usage')
const keyOf = planUsageKey

/** The hub-wide setting that turns it on and off (hub only: nodes follow their hub). */
export const ENABLED_SETTING = 'plan_usage.enabled'

/** Every account the machines' CLIs are signed into, with its windows and machines, and whether the owner has
 *  it on. Read again every minute (the machines read theirs every 5). A hub too old to report it answers an
 *  error: nothing is shown. */
export function usePlanUsage() {
  const keeper = useKeeper()
  return useQuery({
    queryKey: keyOf(keeper?.id ?? '-'),
    enabled: keeper !== null,
    retry: false,
    refetchInterval: 60_000,
    queryFn: async (): Promise<PlanUsage> => unwrap(await createDaemonClient(keeper!).GET('/v1/plan-usage')),
  })
}
