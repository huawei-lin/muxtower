import type { BadgeTone } from '@/components/ui/badge'
import type { AgentState } from '@/lib/api/types'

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
