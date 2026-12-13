import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** How full something is, by how near its limit: quiet until it is high, then the warning tone, then danger. */
export type MeterTone = 'normal' | 'warning' | 'danger'

const fill: Record<MeterTone, string> = { normal: 'bg-fg-muted', warning: 'bg-state-permission', danger: 'bg-danger' }
const ink: Record<MeterTone, string> = { normal: 'text-fg-muted', warning: 'text-state-permission', danger: 'text-danger' }

const clamp = (value: number) => Math.min(100, Math.max(0, value))

/** How much of something is used, as a bar: `value` 0–100, or null when it is not known (an empty track,
 *  nothing guessed). Not a progress bar: nothing is on its way, it is a reading. */
export function Meter({
  value,
  tone = 'normal',
  label,
  className,
}: {
  value: number | null
  tone?: MeterTone
  label: string
  className?: string
}) {
  return (
    <div
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value ?? undefined}
      className={cn('h-1.5 w-full overflow-hidden rounded-full bg-border', className)}
    >
      {value === null ? null : <div className={cn('h-full rounded-full', fill[tone])} style={{ width: `${clamp(value)}%` }} />}
    </div>
  )
}

/** The same as a ring around what it holds (a figure, an icon): in a pill, where a bar has no room. Its
 *  track takes the colour of the text around it, faintly. */
export function Ring({
  value,
  tone = 'normal',
  label,
  children,
}: {
  value: number | null
  tone?: MeterTone
  label: string
  children?: ReactNode
}) {
  const r = 15.5
  const length = 2 * Math.PI * r
  return (
    <span
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value ?? undefined}
      className="relative inline-grid size-10 shrink-0 place-items-center text-xs font-medium tabular-nums"
    >
      <svg viewBox="0 0 36 36" className="absolute inset-0 size-full -rotate-90" aria-hidden>
        <circle cx="18" cy="18" r={r} fill="none" strokeWidth="3" className="stroke-current opacity-20" />
        {value === null ? null : (
          <circle
            cx="18"
            cy="18"
            r={r}
            fill="none"
            strokeWidth="3"
            strokeLinecap="round"
            strokeDasharray={length}
            strokeDashoffset={length * (1 - clamp(value) / 100)}
            className={cn('stroke-current', ink[tone])}
          />
        )}
      </svg>
      <span className={cn('relative flex [&_svg]:size-4', tone !== 'normal' && ink[tone])}>{children}</span>
    </span>
  )
}

/** A small ring beside a row's other marks (22 px), for how full something is: drawn inside a line of text
 *  without making it taller (its box is the line's height, the ring spilling a pixel each side). With
 *  `target`, a press on it is told apart from the row's (`data-ring-target`, `isRingPress`), and a finger gets
 *  a 40 px target around it; it is read as part of the row (`role="img"`). */
export function RingMark({
  value,
  tone = 'normal',
  label,
  target = false,
}: {
  value: number
  tone?: MeterTone
  label: string
  target?: boolean
}) {
  const r = 8.5
  const length = 2 * Math.PI * r
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      data-ring-target={target ? '' : undefined}
      className={cn(
        'relative inline-flex h-5 w-[22px] shrink-0 items-center justify-center self-center',
        target &&
          "pointer-coarse:after:absolute pointer-coarse:after:inset-x-[-9px] pointer-coarse:after:inset-y-[-10px] pointer-coarse:after:content-['']",
      )}
    >
      <svg viewBox="0 0 22 22" className="size-[22px] shrink-0 -rotate-90 overflow-visible" aria-hidden>
        <circle cx="11" cy="11" r={r} fill="none" strokeWidth="3" className="stroke-border" />
        <circle
          cx="11"
          cy="11"
          r={r}
          fill="none"
          strokeWidth="3"
          strokeLinecap="round"
          strokeDasharray={length}
          strokeDashoffset={length * (1 - clamp(value) / 100)}
          className={tone === 'warning' ? 'stroke-state-permission-mark' : tone === 'danger' ? 'stroke-danger' : 'stroke-fg-muted'}
        />
      </svg>
    </span>
  )
}

/** Whether a press landed on a `RingMark` that takes presses of its own (inside a row's link). */
export const isRingPress = (target: EventTarget | null) => target instanceof Element && target.closest('[data-ring-target]') !== null
