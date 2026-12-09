import { queryOptions, useQuery } from '@tanstack/react-query'
import { pushClearAlert, pushClearStatus } from '@/lib/push-clear-status'
import { readPushLog } from '@/lib/push-log'

/** This device's push log (`lib/push-log.ts`), read again every few seconds while shown. Local: no daemon. */
const pushLogQuery = queryOptions({ queryKey: ['local', 'push-log'], queryFn: readPushLog, refetchInterval: 5000 })

const alertQuery = queryOptions({ ...pushLogQuery, select: (log) => pushClearAlert(pushClearStatus(log.map((e) => e.record))) })

export function usePushLog() {
  return useQuery(pushLogQuery)
}

/** What is wrong with clearing notifications on this device, in a line ("2 notifications could not be
 *  cleared"), or null: for where Diagnostics is folded. Draws again only when that line changes. */
export function usePushClearAlert(): string | null {
  const { data } = useQuery(alertQuery)
  return data ?? null
}
