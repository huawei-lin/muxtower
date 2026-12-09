import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'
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
  children,
}: {
  id: string
  title: string
  open: boolean
  onOpenChange: (open: boolean) => void
  /** This change, at once (no fold played): opened by a link, to scroll to what is inside. */
  still?: boolean
  aside?: ReactNode
  children: ReactNode
}) {
  const titleId = `${id}-title`
  const bodyId = `${id}-body`
  return (
    <section id={id} aria-labelledby={titleId} className="flex scroll-mt-4 flex-col">
      <div className="flex min-w-0 items-center gap-2">
        <h2 id={titleId} className={cn(textRole.label, 'shrink-0')}>
          <Button
            variant="plain"
            aria-expanded={open}
            aria-controls={bodyId}
            onClick={() => onOpenChange(!open)}
            className="flex items-center gap-1.5 py-1 text-left pointer-coarse:min-h-10"
          >
            {title}
            <Chevron vertical quiet open={open} className="size-4" />
          </Button>
        </h2>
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
