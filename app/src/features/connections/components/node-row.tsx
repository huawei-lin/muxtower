import { useState } from 'react'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { ink } from '@/components/ui/intents'
import type { Daemon } from '@/lib/daemons/types'
import { useConnection } from '../api/use-connection'
import { judge } from '../model/judge'
import { hops } from '../model/words'
import { PathDrawn } from './path-hops'
import { RowShell } from './row-shell'

/** A computer joined to a hub, reached through it: the hub's path and badge, and one hop more. It is not asked itself.
 *  `direct`: its own address, for while the hub is down. */
export function NodeRow({ hub, name, online, direct }: { hub: Daemon; name: string; online: boolean; direct?: string }) {
  const query = useConnection(hub)
  const [open, setOpen] = useState(false)
  const sub = `Through ${hub.name}${online ? '' : ' · offline'}`
  if (query.data === undefined || query.error) return <RowShell name={name} sub={sub} />
  const judged = judge(hub.url, query.data)
  return (
    <RowShell name={name} sub={sub} verdict={judged.verdict} open={open} onOpenChange={setOpen}>
      <div className="flex min-w-0 flex-col gap-3">
        <PathDrawn hops={hops(judged, hub.name, name)} label={`Path to ${name}`} />
        <p className={ink.body}>The same path as {hub.name}, which passes it on.</p>
        {direct ? (
          <DetailList>
            <DetailItem label="If the hub is down" code copy={direct} copyLabel={`Copy the address of ${name}`}>
              {direct}
            </DetailItem>
          </DetailList>
        ) : null}
      </div>
    </RowShell>
  )
}
