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
import type { ReactNode } from 'react'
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
 *  labels are StatusIcon's (the permission square in its `-mark`, dark enough for a glyph on it). */
const SQUARE: Record<Mark, string> = {
  needs_permission: 'bg-state-permission-mark',
  needs_trust: 'bg-state-permission-mark',
  needs_answer: 'bg-state-question',
  plan_review: 'bg-state-question',
  error: 'bg-state-error',
  busy: 'bg-state-busy motion-safe:animate-pulse motion-safe:[animation-duration:1.6s]',
  idle: 'bg-state-idle',
  unknown: 'bg-state-idle',
  unread: 'bg-accent',
  assistant: 'bg-accent',
}

/** A glyph in the square only where the state needs you, so a calm list stays calm: a lock for an approval
 *  (or a trust prompt), "?" for a question (or a plan to review), "!" for an error. Drawn on a 14-unit box, a
 *  2-unit stroke, in `--color-state-fg`. */
const LOCK = (
  <>
    <rect x="3.5" y="6.5" width="7" height="5" rx="1" fill="currentColor" stroke="none" />
    <path d="M5 6.5V5a2 2 0 0 1 4 0v1.5" />
  </>
)
const ASK = (
  <>
    <path d="M5 5.25a2 2 0 1 1 2.6 1.9c-.4.15-.6.5-.6.9v.45" />
    <circle cx="7" cy="10.75" r="1.1" fill="currentColor" stroke="none" />
  </>
)
const ALERT = (
  <>
    <path d="M7 3v4.75" />
    <circle cx="7" cy="10.75" r="1.1" fill="currentColor" stroke="none" />
  </>
)
const GLYPH: Partial<Record<Mark, ReactNode>> = {
  needs_permission: LOCK,
  needs_trust: LOCK,
  needs_answer: ASK,
  plan_review: ASK,
  error: ALERT,
}

/** A session's state as a small square of its colour (14 px), named for screen readers (`StatusIcon`'s
 *  words), with a glyph where it needs you (`GLYPH`); busy pulses (still under reduced motion). For a
 *  corner of something else (`AvatarTile`): ringed in the ground it stands on (`--row-ground`). */
export function StatusSquare({ state, assistant, unread }: { state: AgentState; assistant?: boolean; unread?: boolean }) {
  const mark = markOf(state, assistant, unread)
  const label = labelOf(mark)
  const glyph = GLYPH[mark]
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      data-state={mark}
      className={cn('flex size-3.5 items-center justify-center rounded ring-2 ring-(--row-ground,var(--color-bg))', SQUARE[mark])}
    >
      {glyph ? (
        <svg
          viewBox="0 0 14 14"
          aria-hidden
          className="size-3.5 text-state-fg"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          {glyph}
        </svg>
      ) : null}
    </span>
  )
}
