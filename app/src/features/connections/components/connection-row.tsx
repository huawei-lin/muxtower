import { useState, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { ink } from '@/components/ui/intents'
import { ApiError } from '@/lib/api/client'
import type { Daemon } from '@/lib/daemons/types'
import { useConnection, useFunnelOff } from '../api/use-connection'
import { funnelOn, judge } from '../model/judge'
import { viaText } from '../model/words'
import { LOST, unanswered } from './funnel-off'
import { PathDetails } from './path-details'
import { RowShell } from './row-shell'

/** Why a daemon has no path to show, or null while it has. */
function silence(daemon: Daemon, { data, error }: Pick<ReturnType<typeof useConnection>, 'data' | 'error'>) {
  if (!daemon.token) return { text: 'Not paired', failed: false }
  if (daemon.rejected) return { text: 'This device was removed: pair again', failed: true }
  if (error instanceof ApiError && error.blockedByGate) return { text: 'Behind a sign-in page: open the daemon and sign in', failed: true }
  if (error) return { text: 'Unreachable', failed: true }
  return data === undefined ? { text: 'Checking…', failed: false } : null
}

/** How this device reaches one daemon: a public one opens by itself. `through`: a joined computer this device talks
 *  to directly while its hub is down. */
export function ConnectionRow({
  daemon,
  through,
  failures,
}: {
  daemon: Daemon
  through?: string
  failures?: (daemon: Daemon) => ReactNode
}) {
  const query = useConnection(daemon)
  const turning = useFunnelOff(daemon)
  const [picked, setPicked] = useState<boolean>()
  const { data } = query
  // Asked to turn Funnel off here: what follows is told in the row, which stays open for it.
  const asked = turning.isSuccess || unanswered(turning.error)
  const quiet = silence(daemon, query)
  if (quiet || data === undefined) {
    const { text, failed } = quiet ?? { text: 'Checking…', failed: false }
    if (asked && failed)
      return (
        <RowShell name={daemon.name} sub={text} failed open onOpenChange={() => turning.reset()}>
          <Banner tone="warning">
            <span className="min-w-0 flex-1">{LOST} On your tailnet it may still answer.</span>
          </Banner>
        </RowShell>
      )
    return <RowShell name={daemon.name} sub={text} failed={failed} />
  }
  const judged = judge(daemon.url, data)
  const open = picked ?? (asked || judged.verdict === 'public' || funnelOn(data))
  // Only what Tailscale says, read after it was asked, is off.
  const off =
    asked && query.dataUpdatedAt > turning.submittedAt && data?.turn_off.state === 'idle' && data.tailnet != null && !funnelOn(data)
  return (
    <RowShell
      name={daemon.name}
      sub={viaText(judged) + (through ? ` · direct, while ${through} is down` : '')}
      verdict={judged.verdict}
      open={open}
      onOpenChange={setPicked}
    >
      <div className="flex flex-col gap-3">
        {off ? (
          <p role="status" className={ink.body}>
            <span className={ink.success}>Off: the internet no longer reaches it through Tailscale Funnel.</span>
          </p>
        ) : null}
        <PathDetails daemon={daemon} path={data} judged={judged} turning={turning} failures={failures?.(daemon)} />
      </div>
    </RowShell>
  )
}
