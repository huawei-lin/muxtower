import {
  CircleAlert,
  CircleCheck,
  CircleDot,
  ClipboardList,
  LoaderCircle,
  MessageCircleQuestion,
  ShieldAlert,
  Sparkles,
} from 'lucide-react'
import { STATE_LABEL } from '@/lib/agent-state'
import type { AgentState } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { stateInk } from './intents'

const ICONS: Record<AgentState, typeof CircleDot> = {
  needs_permission: ShieldAlert,
  needs_trust: ShieldAlert,
  needs_answer: MessageCircleQuestion,
  plan_review: ClipboardList,
  error: CircleAlert,
  busy: LoaderCircle,
  idle: CircleDot,
  unknown: CircleDot,
}

type Mark = 'unread' | 'assistant' | AgentState

/** Which mark a state shows: a finished turn not yet looked at, the concierge at rest, else the state. */
function markOf(state: AgentState, assistant?: boolean, unread?: boolean): Mark {
  const resting = state === 'idle' || state === 'unknown'
  return resting && unread ? 'unread' : resting && assistant ? 'assistant' : state
}

const labelOf = (mark: Mark) => (mark === 'unread' ? 'Finished, unread' : mark === 'assistant' ? STATE_LABEL.idle : STATE_LABEL[mark])

/** A session's state at a glance (with its name for screen readers). `assistant` marks the concierge;
 *  `unread`, a finished turn the owner has not looked at. */
export function StatusIcon({
  state,
  assistant,
  unread,
  className,
}: {
  state: AgentState
  assistant?: boolean
  unread?: boolean
  className?: string
}) {
  const mark = markOf(state, assistant, unread)
  const Icon = mark === 'unread' ? CircleCheck : mark === 'assistant' ? Sparkles : ICONS[mark]
  return <Icon role="img" aria-label={labelOf(mark)} className={cn('size-4 shrink-0', stateInk[mark], className)} />
}

/** The same states as a square of their colour (the session row's avatar corner); the colours and the
 *  labels are StatusIcon's. */
const SQUARE: Record<Mark, string> = {
  needs_permission: 'bg-state-permission',
  needs_trust: 'bg-state-permission',
  needs_answer: 'bg-state-question',
  plan_review: 'bg-state-question',
  error: 'bg-state-error',
  busy: 'bg-state-busy',
  idle: 'bg-state-idle',
  unknown: 'bg-state-idle',
  unread: 'bg-accent',
  assistant: 'bg-accent',
}

/** A session's state as a small square of its colour, named for screen readers (`StatusIcon`'s words), for
 *  a corner of something else (`AvatarTile`): ringed in the ground it stands on (`--row-ground`). */
export function StatusSquare({ state, assistant, unread }: { state: AgentState; assistant?: boolean; unread?: boolean }) {
  const mark = markOf(state, assistant, unread)
  const label = labelOf(mark)
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      data-state={mark}
      className={cn('block size-3 rounded ring-2 ring-(--row-ground,var(--color-bg))', SQUARE[mark])}
    />
  )
}
