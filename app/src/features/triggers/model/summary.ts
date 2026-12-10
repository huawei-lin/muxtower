import { folderLabelForPath } from '@/lib/folder-paths'
import type { FiringOutcome, Trigger, TriggerAction } from '@/lib/api/types'
import { ago } from '@/lib/time'

/** What a trigger does, in a few words: "→ buyer@deals", "start in ~/code", "notify". */
export function actionSummary(action: TriggerAction, home?: string | null): string {
  switch (action.kind) {
    case 'deliver':
      return `→ ${action.to}`
    case 'start':
      return `start in ${folderLabelForPath(action.cwd, home) ?? '~'}${action.machine ? ` on ${action.machine}` : ''}`
    case 'notify':
      return 'notify'
  }
}

/** Its limits, short: "3/h · dedupe 7d"; empty when it has none. */
export function limitsSummary(trigger: Pick<Trigger, 'rate_per_hour' | 'dedupe'>): string {
  const parts: string[] = []
  if (trigger.rate_per_hour) parts.push(`${trigger.rate_per_hour}/h`)
  if (trigger.dedupe) parts.push(`dedupe ${trigger.dedupe.days}d`)
  return parts.join(' · ')
}

export type OutcomeTone = 'success' | 'neutral' | 'idle' | 'permission' | 'error'

/** How each outcome is said and marked: what happened, by tone and by word (never by colour alone). */
export const OUTCOMES: Record<FiringOutcome, { label: string; tone: OutcomeTone; hint: string }> = {
  delivered: { label: 'Delivered', tone: 'success', hint: 'sent to the session' },
  started: { label: 'Started', tone: 'success', hint: 'a new session was started' },
  notified: { label: 'Notified', tone: 'success', hint: 'a notification went out' },
  filtered: { label: 'Filtered', tone: 'neutral', hint: 'a filter did not hold' },
  deduped: { label: 'Duplicate', tone: 'neutral', hint: 'its key was seen before' },
  paused: { label: 'Paused', tone: 'idle', hint: 'the trigger was paused' },
  rate_limited: { label: 'Rate limited', tone: 'permission', hint: 'over its rate per hour' },
  not_approved: { label: 'Not approved', tone: 'idle', hint: 'you have not approved it: nothing was delivered' },
  failed: { label: 'Failed', tone: 'error', hint: 'its action did not go through' },
}

/** An agent's trigger the owner has not approved, said in its row: null once approved. */
export function approvalText(trigger: Pick<Trigger, 'approval'>): string | null {
  if (trigger.approval.state === 'pending') return 'Waiting for approval'
  if (trigger.approval.state === 'rejected') return 'Rejected'
  return null
}

/** What fires it: an agent's watcher runs this on the machine it works on. */
export const fireCommand = (name: string) => `muxtower trigger ${name} --data -`

/** Lowercase letters, digits, - and _: what `muxtower trigger <name>` takes. */
export const NAME_PATTERN = /^[a-z0-9_-]+$/

/** "12m ago", or "just now". */
export function agoText(iso: string, now = Date.now()): string {
  const short = ago(iso, now)
  return short === 'now' ? 'just now' : `${short} ago`
}
