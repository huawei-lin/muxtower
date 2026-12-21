import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button, TOUCH_MIN_HEIGHT } from './button'
import { Fold } from './fold'
import { Chevron } from './indicators'
import { textRole } from './styles'

/**
 * A page section that folds under its heading: the heading is a button (its title and a chevron;
 * `aria-expanded`, `aria-controls` naming the body), and the body folds with `Fold` (not kept while folded).
 * `aside` stands beside the heading, outside the button, for what must show while folded (a warning). The
 * section carries `id`, so a link to `#<id>` lands on its heading. Not `RowToggle`: that is the quiet line
 * under a list row; this is a section's own heading.
 */
export function Disclosure({
  id,
  title,
  open,
  onOpenChange,
  still,
  aside,
  level = 2,
  label,
  children,
}: {
  id: string
  title: string
  open: boolean
  onOpenChange: (open: boolean) => void
  /** This change, at once (no fold played): opened by a link, to scroll to what is inside. */
  still?: boolean
  aside?: ReactNode
  /** The heading's level: 2 for a page's section, 3 for one inside it (its Details). */
  level?: 2 | 3
  /** Its name where `title` alone is not unique on the page ("Details"): said instead of it, by its toggle
   *  and its region alike. */
  label?: string
  children: ReactNode
}) {
  const Heading = level === 2 ? 'h2' : 'h3'
  const titleId = `${id}-title`
  const bodyId = `${id}-body`
  return (
    <section id={id} aria-labelledby={label ? undefined : titleId} aria-label={label} className="flex scroll-mt-4 flex-col">
      {/* Short of room, both give way beside each other: the heading's title wraps, down to its longest word (its
          min-content: never past the edge), and `aside` shrinks as it is built to (a summary truncates, a badge
          stays whole). No row wrap: a folded summary stays beside its heading, in one line. */}
      <div className="flex min-w-0 items-center gap-2">
        <Heading id={titleId} className={level === 2 ? textRole.label : textRole.meta}>
          <Button
            variant="plain"
            aria-expanded={open}
            aria-controls={bodyId}
            aria-label={label}
            onClick={() => onOpenChange(!open)}
            className={cn('flex items-center gap-1.5 py-1 text-left', TOUCH_MIN_HEIGHT)}
          >
            {title}
            <Chevron vertical quiet open={open} className="size-4" />
          </Button>
        </Heading>
        {aside}
      </div>
      <div id={bodyId}>
        <Fold open={open} still={still}>
          <div className="flex flex-col gap-2 pt-1">{children}</div>
        </Fold>
      </div>
    </section>
  )
}
