import { ink } from '@/components/ui/intents'
import type { DaemonConnection } from '@/lib/api/client'
import { useNow } from '@/lib/use-now'
import { useIncidents } from '../api/use-security'
import { counted } from '../model/words'

const WEEK_MS = 7 * 86_400_000

/** The failed sign-ins of a daemon's incidents in the last 7 days, in a line; nothing where there was none (or the
 *  daemon keeps no history). Bursts only: single failures are not kept. */
export function FailedSignIns({ daemon }: { daemon: DaemonConnection & { id: string } }) {
  const { data } = useIncidents(daemon)
  const now = useNow(60_000)
  const lately = data?.pages[0]?.incidents.filter((i) => now - Date.parse(i.last_at) < WEEK_MS) ?? []
  const attempts = lately.reduce((sum, i) => sum + i.attempts, 0)
  if (!attempts) return null
  return (
    <p className={ink.body}>
      <span className={ink.warning}>{counted(attempts, 'failed sign-in')} in bursts in the last 7 days.</span>
    </p>
  )
}
