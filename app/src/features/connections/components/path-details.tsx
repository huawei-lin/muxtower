import type { ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { ink } from '@/components/ui/intents'
import type { ConnectionPath } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { funnelOn, isPlain, type Judgement } from '../model/judge'
import { hops } from '../model/words'
import { FunnelNotice, type Turning } from './funnel-off'
import { PathDrawn } from './path-hops'
import { StepLines, Steps } from './steps'

/** A path that is or may be public, and that the daemon cannot close: how the owner does. */
function StepsNotice({ judged, path }: { judged: Judgement; path: ConnectionPath }) {
  if (judged.verdict === 'private' || !path.steps.length) return null
  const open = judged.verdict === 'public'
  return (
    <Banner tone={open ? 'error' : 'warning'}>
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <span>
          {open ? 'muxtower cannot turn this off: do it where the path is made.' : 'If the internet reaches this address, close it there.'}
        </span>
        <Steps primary steps={path.steps} />
      </div>
    </Banner>
  )
}

/** Which networks LAN mode serves on that computer, in the daemon's words, and the command that limits it. */
function LanMode({ lan }: { lan: NonNullable<ConnectionPath['lan']> }) {
  return (
    <div className="flex min-w-0 flex-col gap-2" data-lan={lan.mode}>
      <p className={ink.body}>{lan.detail}</p>
      <StepLines steps={lan.steps} />
    </div>
  )
}

/** A daemon's row opened: its hops, address and what they mean, then how to take it off the internet. `path` null: a
 *  daemon from before `GET /v1/connection`. */
export function PathDetails({
  daemon,
  path,
  judged,
  turning,
  failures,
}: {
  daemon: Daemon
  path: ConnectionPath | null
  judged: Judgement
  turning: Turning
  /** Failed sign-ins lately, said by a public path. */
  failures?: ReactNode
}) {
  const open = judged.verdict === 'public'
  const byFunnel = open && (judged.via === 'funnel' || judged.via === 'tailscale')
  const funnel = byFunnel || funnelOn(path) || path?.turn_off.state === 'running' || path?.turn_off.state === 'failed'
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <PathDrawn hops={hops(judged, daemon.name)} label={`Path to ${daemon.name}`} />
      <DetailList>
        <DetailItem label="Address" code copy={daemon.url}>
          {daemon.url}
        </DetailItem>
        {path ? (
          <DetailItem label="Seen from" code>
            {path.client}
          </DetailItem>
        ) : null}
      </DetailList>
      <p className={ink.body}>{path ? (judged.note ?? path.detail) : `Update muxtower on ${daemon.name} to see this.`}</p>
      {open && isPlain(daemon.url) ? (
        <p className={ink.body}>
          <span className={ink.warning}>Not encrypted either: this address is plain http.</span>
        </p>
      ) : null}
      {open ? failures : null}
      {path?.lan ? <LanMode lan={path.lan} /> : null}
      {path && funnel ? <FunnelNotice daemon={daemon} path={path} turning={turning} elsewhere={!byFunnel} /> : null}
      {path && !byFunnel ? <StepsNotice judged={judged} path={path} /> : null}
    </div>
  )
}
