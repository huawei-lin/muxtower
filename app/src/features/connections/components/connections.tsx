import type { ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { EmptyState } from '@/components/ui/empty-state'
import { ink, look } from '@/components/ui/intents'
import { isActive, useFallback } from '@/lib/daemons/fallback'
import { useDaemonsStore, useOwnDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { useNodes } from '@/lib/daemons/use-nodes'
import { ConnectionRow } from './connection-row'
import { NodeRow } from './node-row'

type Failures = (daemon: Daemon) => ReactNode

/** A daemon of this device, then the computers joined to it: through it, or directly while it is down. */
function WithNodes({ daemon, failures }: { daemon: Daemon; failures?: Failures }) {
  const down = useFallback((f) => f.down)
  const direct = useDaemonsStore(useShallow((s) => s.daemons.filter((d) => d.via === daemon.id)))
  const nodes = useNodes(daemon.id, !daemon.rejected).data ?? []
  return (
    <>
      <ConnectionRow daemon={daemon} failures={failures} />
      {daemon.id in down
        ? direct
            .filter((d) => isActive(d, down))
            .map((d) => <ConnectionRow key={d.id} daemon={d} through={daemon.name} failures={failures} />)
        : nodes.map((n) => (
            <NodeRow
              key={n.name}
              hub={daemon}
              name={n.label ?? n.name}
              online={n.online}
              direct={direct.find((d) => d.node === n.name)?.url}
            />
          ))}
    </>
  )
}

/** How this device reaches every daemon it is paired with, and the computers joined to them, a row each. */
export function Connections({ failures }: { failures?: Failures }) {
  const daemons = useOwnDaemons()
  if (!daemons.length) return <EmptyState title="No daemons yet" />
  return (
    <div className="flex flex-col gap-2">
      <ul className={`${look.list} flex flex-col`}>
        {daemons.map((d) => (
          <WithNodes key={d.id} daemon={d} failures={failures} />
        ))}
      </ul>
      <p className={`${ink.meta} px-1`}>Public: the internet reaches it. Each daemon tells how this device’s requests arrive.</p>
    </div>
  )
}
