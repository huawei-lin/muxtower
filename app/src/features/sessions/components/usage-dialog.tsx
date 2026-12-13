import { Send } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { ink, look } from '@/components/ui/intents'
import { Loading, Skeleton } from '@/components/ui/skeleton'
import type { Session, SessionUsage } from '@/lib/api/types'
import { useHandNote, useHandoffTargets } from '@/lib/handoff'
import { usageProblem, useSessionUsage } from '../api/use-session-usage'
import { askText, deviceZone } from '../model/usage'
import { useNow } from '@/lib/use-now'
import { FreshStartDialog } from './fresh-start-dialog'
import { CacheRewrites, Coverage, CurrentContext, LastDays, Lifetime, PromptCache } from './usage-sections'

/** A session's context and token usage (its ⓘ, its ring, its ⋯ "Context & usage"): read-only, its days in
 *  this device's zone; from it the owner may ask the project's hand-off role to look, never by itself. */
export function UsageDialog({ daemonId, session, onClose }: { daemonId: string; session: Session; onClose: () => void }) {
  return (
    <Dialog open onOpenChange={(open) => open || onClose()}>
      <DialogContent title="Context & usage" description={session.name} className="sm:max-w-lg">
        <UsageBody daemonId={daemonId} session={session} />
      </DialogContent>
    </Dialog>
  )
}

export function UsageBody({ daemonId, session, now: fixed }: { daemonId: string; session: Session; now?: number }) {
  const [zone] = useState(deviceZone)
  const [fresh, setFresh] = useState(false)
  const query = useSessionUsage(daemonId, session.id, zone)
  const now = fixed ?? query.dataUpdatedAt
  const ticking = useNow(30_000) // the cache's countdown: by this device's clock
  const clock = fixed ?? Math.max(ticking, now)
  if (query.isPending)
    return (
      <Loading label="Loading usage…">
        <div className="flex flex-col gap-3">
          <Skeleton shape="title" />
          <Skeleton shape="line" />
          <Skeleton shape="block" />
        </div>
      </Loading>
    )
  if (query.isError) {
    const problem = usageProblem(query.error)
    if (problem === 'none') return <p className={ink.hint}>No usage data for this session’s agent.</p>
    return (
      <Banner tone={problem === 'offline' ? 'warning' : 'error'}>
        <div className="flex flex-col items-start gap-2">
          <span>{problem === 'offline' ? 'Its computer is offline: its usage cannot be read now.' : query.error.message}</span>
          <Button variant="outline" size="sm" onClick={() => void query.refetch()} disabled={query.isFetching}>
            {query.isFetching ? 'Retrying…' : 'Retry'}
          </Button>
        </div>
      </Banner>
    )
  }
  const usage = query.data
  return (
    <div className="flex flex-col gap-4">
      <CurrentContext usage={usage} now={now} />
      <PromptCache
        usage={usage}
        now={clock}
        onFreshStart={session.capabilities.fresh_start && !session.fresh_start ? () => setFresh(true) : undefined}
      />
      {fresh ? <FreshStartDialog daemonId={daemonId} session={session} onClose={() => setFresh(false)} /> : null}
      <LastDays usage={usage} now={now} />
      <CacheRewrites usage={usage} now={now} />
      <Lifetime usage={usage} now={now} />
      <Coverage usage={usage} />
      <AskAbout session={session} usage={usage} />
    </div>
  )
}

/** Why the project's hand-off role cannot be asked from here, or null when it can. */
export function askBlocked(
  project: string | null | undefined,
  targets: { default_role?: string | null; roles: { role: string; sessions: number }[] } | undefined,
): string | null {
  if (!project) return 'This session has no project to ask in.'
  if (!targets) return 'Looking for whom to ask…'
  const role = targets.default_role
  if (!role) return `${project} has no default hand-off role: set one from its group header’s ⋯.`
  const holders = targets.roles.find((r) => r.role.toLowerCase() === role.toLowerCase())?.sessions ?? 0
  if (holders === 0) return `No session holds ${role} in ${project} now.`
  if (holders > 1) return `${holders} sessions hold ${role} in ${project}: hand it from the Inbox to pick one.`
  return null
}

/** (f) Asks the project's hand-off role (its PM, as the owner set it) to look at this session: a note made
 *  from what is shown, sent only once confirmed. */
export function AskAbout({ session, usage }: { session: Session; usage: SessionUsage }) {
  const project = session.project ?? null
  const targets = useHandoffTargets(project)
  const hand = useHandNote()
  const [asking, setAsking] = useState(false)
  const role = targets.data?.default_role ?? null
  const blocked = askBlocked(project, targets.isError ? { roles: [] } : targets.data)
  const text = askText(session.name, session.id, usage)
  return (
    <div className="flex flex-col gap-1.5">
      <Button variant="outline" disabled={blocked !== null} onClick={() => setAsking(true)}>
        {role ? `Ask ${role} about this session` : 'Ask about this session'}
      </Button>
      {blocked ? <p className={ink.meta}>{blocked}</p> : null}
      {hand.isSuccess ? (
        <p role="status" className={ink.meta}>
          Sent to {role} in {project}, and kept in your Inbox.
        </p>
      ) : null}
      {asking && role && project ? (
        <ConfirmDialog
          weight="normal"
          title={`Ask ${role} about ${session.name}?`}
          description={`This note goes to ${role} in ${project} as a team task, and stays in your Inbox.`}
          action={
            <>
              <Send /> Send
            </>
          }
          progress={hand}
          onConfirm={() => hand.mutate({ project, role, text }, { onSuccess: () => setAsking(false) })}
          onCancel={() => {
            hand.reset()
            setAsking(false)
          }}
        >
          <p className={`${look.output} p-2 whitespace-pre-wrap`}>{text}</p>
        </ConfirmDialog>
      ) : null}
    </div>
  )
}
