import type { Session } from '@/lib/api/types'

/** It waits for the owner, as the daemon says (`needs_you`: its agent is stopped on a prompt, or a trigger its
 *  agent made waits for approval, which does not hold the agent up). What every "needs you" counts, sorts and
 *  marks by; `needs_attention` alone is about the agent's prompt (its pending action, quick approval). A daemon
 *  from before `needs_you` does not send it: its `needs_attention`, then (it has no trigger approvals). */
export const needsYou = (session: Pick<Session, 'needs_you' | 'needs_attention'>): boolean =>
  (session.needs_you as boolean | undefined) ?? session.needs_attention
