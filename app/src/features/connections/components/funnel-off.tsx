import { ShieldOff } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { ink } from '@/components/ui/intents'
import { ApiError } from '@/lib/api/client'
import type { ConnectionPath } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import type { useFunnelOff } from '../api/use-connection'
import { sameOrigin } from '../model/judge'
import { Steps } from './steps'

export type Turning = ReturnType<typeof useFunnelOff>

/** The request got no answer (not a refusal): it may have arrived, and closed the path it came by. */
export const unanswered = (error: Error | null) => error !== null && !(error instanceof ApiError)

export const LOST = 'No answer: this device may have lost this path.'

function Confirm({ daemon, url, turning, onClose }: { daemon: Daemon; url: string; turning: Turning; onClose: () => void }) {
  const mine = sameOrigin(daemon.url, url)
  return (
    <ConfirmDialog
      weight="destructive"
      title="Turn public exposure off?"
      description={
        mine
          ? `This device loses ${daemon.name} unless it is on your tailnet. So does every other device outside it.`
          : `Every device outside your tailnet loses ${daemon.name}.`
      }
      action={
        <>
          <ShieldOff /> Turn off
        </>
      }
      progress={unanswered(turning.error) ? { isPending: false, error: null } : turning}
      onConfirm={() => turning.mutate(url, { onSettled: (_, error) => (error instanceof ApiError ? undefined : onClose()) })}
      onCancel={onClose}
    >
      <DetailList>
        <DetailItem label="Address" code copy={url} copyLabel="Copy the tailnet address">
          {url}
        </DetailItem>
      </DetailList>
      <p className={ink.hint}>Copy it first: this address keeps working on your tailnet.</p>
    </ConfirmDialog>
  )
}

/**
 * Tailscale Funnel has this daemon on the internet: the button that turns it off, where the daemon can (`funnel_url`),
 * else the steps. `elsewhere`: not the path this device takes itself.
 */
export function FunnelNotice({
  daemon,
  path,
  turning,
  elsewhere,
}: {
  daemon: Daemon
  path: ConnectionPath
  turning: Turning
  elsewhere: boolean
}) {
  const [asking, setAsking] = useState(false)
  const running = path.turn_off.state === 'running'
  const url = path.funnel_url
  return (
    <Banner tone="error">
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        {/* Not known (null) after a turn-off that failed: its own message says so. */}
        {path.tailnet || !path.turn_off.message ? (
          <span>
            {elsewhere
              ? 'Tailscale Funnel is on: the internet reaches this daemon too, though not by this device’s path.'
              : 'Anyone on the internet can try to sign in here.'}
          </span>
        ) : null}
        {path.turn_off.message ? <span className={ink.danger}>{path.turn_off.message}</span> : null}
        {unanswered(turning.error) && !running ? <span className={ink.danger}>That got no answer. Try again.</span> : null}
        {url || running ? (
          <Button size="sm" variant="danger" className="self-start" disabled={running} onClick={() => setAsking(true)}>
            <ShieldOff /> {running ? 'Turning off…' : 'Turn public exposure off'}
          </Button>
        ) : (
          <Steps primary steps={path.funnel_steps.length ? path.funnel_steps : path.steps} />
        )}
      </div>
      {asking && url ? <Confirm daemon={daemon} url={url} turning={turning} onClose={() => setAsking(false)} /> : null}
    </Banner>
  )
}
