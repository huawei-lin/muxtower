import { Link } from '@tanstack/react-router'
import { Gauge, Info } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { ink } from '@/components/ui/intents'
import { Popover } from '@/components/ui/popover'
import type { Session } from '@/lib/api/types'
import { useDaemon, useOwnDaemons } from '@/lib/daemons/store'
import { useSession } from '../api/use-sessions'
import { sessionDetails } from '../model/details'
import { agentOf } from '../model/facets'
import { AgentMark } from './agent-mark'
import { UsageDialog } from './usage-dialog'
import { ringOf, tokens } from '../model/usage'

/** The ⓘ at the end of a session header's tags: every fact about the session, as a popover (a sheet on a
 *  phone), each said the same way, paths and ids copyable; a side chat or a fork also links to the session
 *  it came from. Its context and token usage open from it (`UsageDialog`). */
export function SessionDetails({ daemonId, session }: { daemonId: string; session: Session }) {
  const [usage, setUsage] = useState(false)
  return (
    <>
      <Popover
        title="Session details"
        trigger={
          <Button variant="ghost" size="icon-xs" aria-label="Session details" title="Session details">
            <Info aria-hidden />
          </Button>
        }
      >
        <DetailsBody daemonId={daemonId} session={session} />
        <Button variant="outline" size="sm" onClick={() => setUsage(true)}>
          <Gauge aria-hidden /> Context & usage
          {session.context ? <span className={ink.quiet}>{contextBrief(session)}</span> : null}
        </Button>
      </Popover>
      {usage ? <UsageDialog daemonId={daemonId} session={session} onClose={() => setUsage(false)} /> : null}
    </>
  )
}

function DetailsBody({ daemonId, session }: { daemonId: string; session: Session }) {
  const parent = useSession(daemonId, session.fork_of ?? '').session
  const mark = session.runtime_icon ? { daemonId, id: session.runtime_icon, runtime: session.runtime } : null
  // Which daemon reported it, where this device pairs with more than one of its own (a hub's node reached
  // directly is no daemon of its own): the list's rows leave it to this page.
  const daemon = useDaemon(daemonId)
  const several = useOwnDaemons().length > 1
  return (
    <DetailList>
      {session.fork_of ? (
        <DetailItem label={session.side_chat ? 'Side chat of' : 'Fork of'}>
          <Link to="/d/$daemonId/s/$sessionId" params={{ daemonId, sessionId: session.fork_of }} search={true} className={ink.link}>
            {parent?.name ?? 'another session'}
          </Link>
        </DetailItem>
      ) : null}
      {several && daemon ? <DetailItem label="Daemon">{daemon.name}</DetailItem> : null}
      {sessionDetails(session).map((d) => (
        <DetailItem key={d.label} label={d.label} code={d.code} copy={d.copy} copyLabel={`Copy the ${d.label.toLowerCase()}`}>
          {d.label === 'Agent' ? (
            <span className="inline-flex items-center gap-1.5">
              <AgentMark decorative agent={agentOf(session)} mark={mark} />
              {d.value}
            </span>
          ) : (
            d.value
          )}
        </DetailItem>
      ))}
    </DetailList>
  )
}

/** The context in a few characters, beside the button: "344k / 400k", or its share once the ring would show. */
function contextBrief(session: Session): string {
  const context = session.context!
  const ring = ringOf(context)
  if (ring) return `${ring.percent}%`
  return context.threshold ? `${tokens(context.tokens)} / ${tokens(context.threshold)}` : tokens(context.tokens)
}
