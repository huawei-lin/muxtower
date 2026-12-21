import { ArrowRight } from 'lucide-react'
import { Children, type ReactNode } from 'react'
import { cn } from '@/lib/cn'

const TONES = {
  normal: 'border-border bg-surface',
  warning: 'border-state-permission bg-state-permission-soft',
  danger: 'border-state-error bg-state-error-soft',
} as const

/** The places a path goes through, in order, an arrow between two (`PathHop`s); wraps where they do not fit, an
 *  arrow staying with the hop it leads to. */
export function PathHops({ label, children }: { label: string; children: ReactNode }) {
  return (
    <ol aria-label={label} className="flex min-w-0 flex-wrap items-center gap-2">
      {Children.toArray(children).map((hop, i) => (
        <li key={i} className="flex max-w-full min-w-0 items-center gap-2">
          {i ? <ArrowRight aria-hidden className="size-4 shrink-0 text-fg-muted" /> : null}
          {hop}
        </li>
      ))}
    </ol>
  )
}

/** One place on a path: an icon, its name and a quiet line. `tone` marks the one that decides how private the path
 *  is, whose `sub` says why in words. A long name wraps, never cut. */
export function PathHop({
  icon,
  title,
  sub,
  tone = 'normal',
}: {
  icon: ReactNode
  title: string
  sub?: string
  tone?: keyof typeof TONES
}) {
  return (
    <span
      className={cn('flex min-w-0 items-center gap-2 rounded-md border px-2 py-1.5 text-sm [&_svg]:size-4 [&_svg]:shrink-0', TONES[tone])}
    >
      {icon}
      <span className="flex min-w-0 flex-col">
        <span className="font-medium break-words text-fg">{title}</span>
        {sub ? <span className="text-xs text-fg-muted">{sub}</span> : null}
      </span>
    </span>
  )
}
