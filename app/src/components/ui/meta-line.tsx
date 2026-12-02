import { Children, Fragment, type HTMLAttributes, type ReactNode } from 'react'
import type { AgentState } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { stateTone, text } from './styles'

/**
 * A line of facts under a title, as plain text: small, in the muted ink, the items parted by "·" (never
 * pills, so its first letter starts on the title's edge). One line always: each item is cut with an ellipsis
 * as it needs (its own `className` says how it gives way: `shrink-0`, a `max-w-*`), and `trailing` (a
 * control such as ⓘ) stays whole after them.
 */
export function MetaLine({
  children,
  trailing,
  className,
  ...rest
}: { children: ReactNode; trailing?: ReactNode } & HTMLAttributes<HTMLDivElement>) {
  const items = Children.toArray(children).filter(Boolean)
  return (
    <div className={cn('flex min-w-0 items-center gap-1.5 text-xs whitespace-nowrap text-fg-muted', className)} {...rest}>
      {items.length ? (
        <span className="flex min-w-0 items-center gap-1.5 overflow-hidden">
          {items.map((item, i) => (
            <Fragment key={i}>
              {i ? (
                <span aria-hidden data-separator className="shrink-0">
                  ·
                </span>
              ) : null}
              {item}
            </Fragment>
          ))}
        </span>
      ) : null}
      {trailing}
    </div>
  )
}

/** A session state as a word in its state's colour (where a badge would be too much: a meta line); with no
 *  `state` (archived, offline…), in the text's own colour. */
export function StateText({ state, children, className }: { state?: AgentState; children: ReactNode; className?: string }) {
  return <span className={cn(text({ tone: state ? stateTone[state] : 'fg', weight: 'medium' }), 'shrink-0', className)}>{children}</span>
}
