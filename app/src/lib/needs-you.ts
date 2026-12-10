import type { Session } from '@/lib/api/types'

/** It waits for the owner: its agent is stopped on a prompt (`needs_attention`), or a trigger its agent made waits
 *  for approval (`trigger_approvals`, which does not hold the agent up). What every "needs you" counts, sorts and
 *  marks by; `needs_attention` alone is about the agent's prompt (its pending action, quick approval). */
export const needsYou = (session: Pick<Session, 'needs_attention' | 'trigger_approvals'>): boolean =>
  session.needs_attention || !!session.trigger_approvals?.length
