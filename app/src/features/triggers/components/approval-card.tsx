import { Check, Pencil, ShieldQuestionMark, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { ink, look } from '@/components/ui/intents'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import type { Session, Trigger } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { TriggerChangedError, useDecideTrigger, useTriggers } from '../api/use-triggers'
import { fireCommand, limitsSummary } from '../model/summary'
import { sessionsFor } from '../model/targets'
import { TriggerDialog } from './trigger-dialog'

/** A session said for the owner: its name, then role@project when it has them. */
function said(session: Session | undefined, fallback: string): string {
  if (!session) return fallback
  const where = session.team_role && session.project ? `${session.team_role}@${session.project}` : session.project
  return where ? `${session.name} (${where})` : session.name
}

/** Whom a deliver action reaches: a session by its id as `said`; a role as role@project, with who holds it now
 *  ("lead@acme (currently: Planner)"), since it follows the role, not that session. */
export function reachesText(to: string, sessions: Session[]): string {
  const found = sessionsFor(to, sessions)
  if (!to.includes('@')) return said(found[0], to)
  const now = found.map((s) => s.name).join(', ')
  return now ? `${to} (currently: ${now})` : `${to} (nobody holds it now)`
}

/** The hub's sessions, to name who made a trigger and whom it reaches. */
function useHubSessions(daemonId: string): Session[] {
  const { entries } = useSessionEntries()
  return entries.filter((e) => e.daemon.id === daemonId).map((e) => e.session)
}

/**
 * One trigger an agent made, waiting for the owner: its instruction (what the agent will do with each event),
 * whom it reaches, which session made it, its limits and the command its watcher fires it with; Approve (after a
 * word of what it means), Reject, or Edit (the trigger's form: the owner's fix keeps its approval, given next).
 * Until approved its events are logged and dropped.
 */
export function TriggerApprovalCard({ daemonId, trigger, sessions }: { daemonId: string; trigger: Trigger; sessions: Session[] }) {
  const decide = useDecideTrigger(daemonId)
  const [confirming, setConfirming] = useState(false)
  const [editing, setEditing] = useState(false)
  const to = trigger.action.kind === 'deliver' ? trigger.action.to : null
  const target = to ? reachesText(to, sessions) : trigger.action.kind === 'start' ? 'A new session' : 'You (a notification)'
  const limits = limitsSummary(trigger)
  const maker = trigger.origin?.session_id
  const madeBy = maker
    ? said(
        sessions.find((s) => s.id === maker),
        maker,
      )
    : 'You'
  const rejecting = decide.isPending && decide.variables?.decision === 'reject'
  return (
    <li className={`${look.alertCard} flex flex-col gap-2 p-3`} data-component="trigger-approval" aria-label={`Trigger ${trigger.name}`}>
      <div className="flex items-center gap-1.5">
        <ShieldQuestionMark aria-hidden className="size-4" />
        <span className={ink.strong}>Approve trigger {trigger.name}?</span>
      </div>
      <p className={ink.hint}>An agent made it. Until you approve it, its events are logged and dropped.</p>
      {trigger.instruction ? <p className={`${look.panel} ${ink.body} p-2 whitespace-pre-wrap`}>{trigger.instruction}</p> : null}
      <DetailList>
        <DetailItem label="Reaches">{target}</DetailItem>
        <DetailItem label="Made by">{madeBy}</DetailItem>
        <DetailItem label="Limits">{limits || 'none'}</DetailItem>
        <DetailItem label="Fired by" code copy={fireCommand(trigger.name)} copyLabel="Copy the command">
          {fireCommand(trigger.name)}
        </DetailItem>
      </DetailList>
      {decide.error && !confirming ? <Banner tone="error">{decide.error.message}</Banner> : null}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" size="sm" className="mr-auto" disabled={decide.isPending} onClick={() => setEditing(true)}>
          <Pencil /> Edit
        </Button>
        <Button variant="outline" size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ trigger, decision: 'reject' })}>
          <X /> {rejecting ? 'Rejecting…' : 'Reject'}
        </Button>
        <Button variant="primary" size="sm" disabled={decide.isPending} onClick={() => setConfirming(true)}>
          <Check /> Approve
        </Button>
      </div>
      {confirming ? (
        <ConfirmDialog
          // it can be undone: rejected or paused at any time
          weight="normal"
          title={`Approve ${trigger.name}?`}
          description={`Each event its watcher sends reaches ${target} with this instruction. You can pause or reject it later.`}
          action={
            <>
              <Check /> Approve
            </>
          }
          progress={decide}
          onConfirm={() =>
            decide.mutate(
              { trigger, decision: 'approve' },
              {
                onSuccess: () => setConfirming(false),
                // Changed since it was shown: the card shows it as it is now, and says so; nothing was approved.
                onError: (error) => error instanceof TriggerChangedError && setConfirming(false),
              },
            )
          }
          onCancel={() => setConfirming(false)}
        />
      ) : null}
      {editing ? <TriggerDialog daemonId={daemonId} trigger={trigger} onClose={() => setEditing(false)} /> : null}
    </li>
  )
}

/** Every trigger of the hub's that waits for the owner's approval, as cards; nothing when none does. */
export function TriggerApprovals({ daemonId, className }: { daemonId: string; className?: string }) {
  const triggers = useTriggers(daemonId)
  const sessions = useHubSessions(daemonId)
  const pending = (triggers.data ?? []).filter((t) => t.approval.state === 'pending')
  if (!pending.length) return null
  return (
    <section aria-label="Triggers to approve" className={cn('flex flex-col gap-2', className)}>
      <ul className="flex flex-col gap-2">
        {pending.map((t) => (
          <TriggerApprovalCard key={t.id} daemonId={daemonId} trigger={t} sessions={sessions} />
        ))}
      </ul>
    </section>
  )
}

/** In a session's view, as its agent's prompt is: the triggers its agent made that wait for the owner (the hub
 *  lists them on the session, `trigger_approvals`), each as its card. The triggers are read again, once, when
 *  the session names one they do not show yet. */
export function SessionTriggerApprovals({ daemonId, session }: { daemonId: string; session: Session }) {
  const triggers = useTriggers(daemonId)
  const sessions = useHubSessions(daemonId)
  const asked = (session.trigger_approvals ?? []).map((a) => a.id)
  const pending = (triggers.data ?? []).filter((t) => asked.includes(t.id) && t.approval.state === 'pending')
  const behind = !!triggers.data && pending.length < asked.length && !triggers.isFetching
  const refetch = triggers.refetch
  const key = asked.join(' ')
  // Once per set of triggers named: a list that still does not show one (decided meanwhile, the session's
  // view not yet told) is not asked again and again, which would fetch without end.
  const askedFor = useRef<string | null>(null)
  useEffect(() => {
    if (!behind || askedFor.current === key) return
    askedFor.current = key
    void refetch()
  }, [behind, key, refetch])
  if (!pending.length) return null
  return (
    <ul aria-label="Triggers to approve" className="flex flex-col gap-2">
      {pending.map((t) => (
        <TriggerApprovalCard key={t.id} daemonId={daemonId} trigger={t} sessions={sessions} />
      ))}
    </ul>
  )
}
