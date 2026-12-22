import type { HTMLAttributes, ReactNode } from 'react'
import type { AgentState } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { stateTone } from './styles'

/** What an agent waits on the owner for, in the tone of its session's state (`stateTone`): a question's
 *  (`state-question`), else a permission's (`state-permission`: a tool, trust, a dialog). Colour means state
 *  here, so the tone is never picked by hand. */
type PromptTone = 'permission' | 'question'
const toneOf = (state: AgentState): PromptTone => (stateTone[state] === 'question' ? 'question' : 'permission')

const RULE: Record<PromptTone, string> = {
  permission: 'before:bg-state-permission',
  question: 'before:bg-state-question',
}
const SOFT: Record<PromptTone, string> = { permission: 'bg-state-permission-soft', question: 'bg-state-question-soft' }
const INK: Record<PromptTone, string> = { permission: 'text-state-permission-mark', question: 'text-state-question' }

/**
 * A prompt docked at a pane's bottom, where the message box is (the session's conversation): raised over what
 * scrolls above it, ruled in its tone along its top, the whole width. Not modal and not a history layer: the
 * page around it stays usable. Its body scrolls inside it past `max-h` (set by the caller's layout), so a long
 * form never covers more of the conversation than that. Its bottom keeps the safe area.
 */
export function PromptSheet({ state, className, ...props }: HTMLAttributes<HTMLElement> & { state: AgentState }) {
  return (
    <section
      className={cn(
        "relative flex min-h-0 shrink-0 flex-col border-t border-border bg-surface pt-1 pb-[env(safe-area-inset-bottom)] shadow-card before:absolute before:inset-x-0 before:top-0 before:h-1 before:content-['']",
        RULE[toneOf(state)],
        className,
      )}
      {...props}
    />
  )
}

/** A docked prompt's body: the part that scrolls, at the bar's padding. */
export function PromptSheetBody({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('flex min-h-0 flex-col overflow-y-auto px-3 py-3 sm:px-4', className)} {...props} />
}

/**
 * The prompt's head, one line on its tone's soft ground: its icon and "Needs you" in the tone, what is asked
 * (cut with an ellipsis, never wrapped), then `trail` (a control). Also alone, for a prompt put aside while
 * the owner replies (over the message box).
 */
export function NeedsYouLine({
  state,
  icon,
  children,
  trail,
  className,
}: {
  state: AgentState
  icon: ReactNode
  children: ReactNode
  trail?: ReactNode
  className?: string
}) {
  const tone = toneOf(state)
  return (
    <div className={cn('flex min-h-10 items-center gap-2 px-3 py-1 sm:px-4', SOFT[tone], className)}>
      <span aria-hidden className={cn('flex shrink-0 items-center [&_svg]:size-4', INK[tone])}>
        {icon}
      </span>
      <span className={cn('shrink-0 text-xs font-semibold tracking-wide uppercase', INK[tone])}>Needs you</span>
      <span className="min-w-0 flex-1 truncate text-sm font-medium text-fg">{children}</span>
      {trail ? <span className="flex shrink-0 items-center gap-1">{trail}</span> : null}
    </div>
  )
}

/** The number before an option: the key that picks it. `on`: picked (filled in the accent); `filled`: on a
 *  filled button, in its text's colour. */
export function OptionNumber({ n, on = false, filled = false }: { n: number; on?: boolean; filled?: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        'mt-px flex size-5 shrink-0 items-center justify-center rounded border font-mono text-xs',
        filled ? 'border-current' : on ? 'border-accent bg-accent text-accent-fg' : 'border-border text-fg-muted',
      )}
    >
      {n}
    </span>
  )
}

/** A question's mark in a row of tabs: answered (the success tone) or not yet. */
export function AnsweredDot({ on }: { on: boolean }) {
  return <span aria-hidden className={cn('size-1.5 shrink-0 rounded-full', on ? 'bg-success' : 'bg-border')} />
}
