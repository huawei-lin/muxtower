import type { BadgeTone } from '@/components/ui/badge'
import type { AgentState, PendingAction } from '@/lib/api/types'

export const STATE_LABEL: Record<AgentState, string> = {
  needs_permission: 'Needs approval',
  needs_answer: 'Has a question',
  needs_trust: 'Trust prompt',
  plan_review: 'Plan to review',
  error: 'Error',
  busy: 'Working',
  idle: 'Idle',
  unknown: 'Unknown',
}

/** A dialog of the agent's that muxtower knows only as one (`pending.kind`: a tip, /config, "Resume this
 *  conversation?"): not a question of the agent's. Its `pending.detail` is the dialog's title. */
export const DIALOG_KIND = 'dialog'

/** The agent's name as people read it ("Claude Code"): the daemon's `runtime_label`; from a daemon too old to
 *  send one, its runtime's name; "agent" when not even that is known. */
export function runtimeLabel(session: { runtime?: string | null; runtime_label?: string | null }): string {
  return session.runtime_label || session.runtime || 'agent'
}

/** What a session in such a dialog waits on: "Waiting on a Claude Code dialog". Without its agent's name, a
 *  dialog. */
export function dialogReason(label?: string | null): string {
  if (!label) return 'Waiting on a dialog'
  return `Waiting on ${/^[aeiou]/i.test(label) ? 'an' : 'a'} ${label} dialog`
}

/** The agent's own panel the owner opened (`pending.kind`: Claude Code's /config, /status, /usage): it asks
 *  nothing, so it never needs the owner; what is typed waits until it closes, and Deny closes it (Esc). */
export const PANEL_KIND = 'panel'

type ErrorKind = NonNullable<PendingAction['error']>['kind']

/** Why a session's last turn failed (`pending.error.kind`), and what ends it. */
const ERROR_KIND: Record<ErrorKind, { title: string; then: string }> = {
  login_required: { title: 'Signed out', then: 'Sign in there, then send a message.' },
  subscription: { title: 'Its plan doesn’t allow this', then: 'Change its plan or account, then send a message.' },
  usage_limit: { title: 'Usage limit reached', then: 'It can go on once the limit resets.' },
  rate_limited: { title: 'Rate limited', then: 'This usually passes by itself. Send a message to go on.' },
  connection: { title: 'Connection problem', then: 'This usually passes by itself. Send a message to go on.' },
  unknown: { title: 'Its last turn failed', then: 'Send a message to go on.' },
}

/** That, in words; a daemon from before `error`, or a kind newer than this app, is told as unknown. */
export const errorWords = (pending: Pick<PendingAction, 'error'>) => ERROR_KIND[pending.error?.kind ?? 'unknown'] ?? ERROR_KIND.unknown

/** A state's name, or "In a dialog" for such a dialog. */
export function stateLabel(state: AgentState, kind?: string | null): string {
  return kind === DIALOG_KIND && state !== 'idle' && state !== 'busy' ? 'In a dialog' : STATE_LABEL[state]
}

export const STATE_TONE: Record<AgentState, BadgeTone> = {
  needs_permission: 'permission',
  needs_answer: 'question',
  needs_trust: 'permission',
  plan_review: 'question',
  error: 'error',
  busy: 'busy',
  idle: 'idle',
  unknown: 'idle',
}
