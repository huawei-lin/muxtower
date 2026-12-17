import { ChevronDown, ChevronRight, LoaderCircle } from 'lucide-react'
import type { AgentState } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { stateTone, text } from './styles'

type Tone = NonNullable<Parameters<typeof text>[0]>['tone']

/** Something on its way: a turning circle, in a tone. */
export function Spinner({ tone, className, label }: { tone?: Tone; className?: string; label?: string }) {
  return (
    <LoaderCircle
      className={cn('size-4 shrink-0 animate-spin', text({ tone }), className)}
      aria-hidden={label ? undefined : true}
      aria-label={label}
    />
  )
}

/** A fold's chevron: right when closed, down when open, turning between; `vertical`: down when closed, up
 *  when open (what opens below a card). */
export function Chevron({
  open,
  vertical = false,
  quiet = false,
  className,
}: {
  open: boolean
  vertical?: boolean
  quiet?: boolean
  className?: string
}) {
  const Icon = vertical ? ChevronDown : ChevronRight
  return (
    <Icon
      aria-hidden
      className={cn(
        'shrink-0 transition-transform',
        open && (vertical ? 'rotate-180' : 'rotate-90'),
        quiet && text({ tone: 'muted' }),
        className,
      )}
    />
  )
}

const DOT = {
  accent: 'bg-accent',
  danger: 'bg-danger',
  idle: 'bg-state-idle',
  warning: 'bg-state-permission',
  success: 'bg-success',
  muted: 'bg-fg-muted/50',
  question: 'bg-state-question',
  busy: 'bg-state-busy',
  error: 'bg-state-error',
} as const

/** A small round mark in a tone, pulsing while something goes on. */
export function Dot({ tone, pulse = false, className }: { tone: keyof typeof DOT; pulse?: boolean; className?: string }) {
  return <span aria-hidden className={cn('size-2.5 shrink-0 rounded-full', DOT[tone], pulse && 'animate-pulse', className)} />
}

/** A session's state as a dot in its state's tone (`stateTone`), smaller than a `Dot`, where a word beside
 *  it names the state (a team's member row). Not `StatusIcon`: it has no shape of its own, so it never stands
 *  alone. Not `StatusDot`: that is a machine's. */
export function StateDot({ state, className }: { state: AgentState; className?: string }) {
  return <Dot tone={stateTone[state]} className={cn('size-2', className)} />
}

/** A mark on an icon button's top-right corner, for what waits on the owner: a count (`count`, "99+" past 99:
 *  sessions that need them) or, with none, a dot (`alert`: a daemon wanting a look); ringed in the header's
 *  ground so it reads as the button's, not as the state of what is beside it. Nothing when there is neither.
 *  The button is `relative` and square, its glyph half its size (`HeaderButton`), so one rule places either
 *  mark at every size: centred on the glyph's top-right corner, a quarter of the button in from its own. A
 *  count badge is centred there only as wide as one digit: a wider one ("12", "99+") keeps its right edge
 *  and grows leftward from the corner, over the glyph. Its meaning is in the button's name. */
export function CornerMark({ count = 0, alert = false }: { count?: number; alert?: boolean }) {
  if (count > 0)
    return (
      <span
        aria-hidden
        data-component="corner mark"
        className="absolute top-[calc(25%-9px)] right-[calc(25%-9px)] min-w-4.5 rounded-full bg-state-permission px-1 text-center text-xs leading-4.5 font-semibold text-bg tabular-nums ring-2 ring-bg"
      >
        {count > 99 ? '99+' : count}
      </span>
    )
  if (alert)
    return (
      <span
        aria-hidden
        data-component="corner mark"
        className="absolute top-[calc(25%-5px)] right-[calc(25%-5px)] size-2.5 rounded-full bg-state-permission ring-2 ring-bg"
      />
    )
  return null
}
