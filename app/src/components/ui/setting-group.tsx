import { useId, useState, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button, TOUCH_MIN_HEIGHT } from './button'
import { Fold } from './fold'
import { Chevron } from './indicators'
import { ink, look } from './intents'

/**
 * A group of settings on a settings page: its title, then one outlined list of `SettingRow`s ruled apart by
 * hairlines. `picker` (a runtime's or a device's, what the rows below are about) comes first in the list; `more`
 * last: the rows the group keeps folded (`SettingMore`). The list is a size container, so a row that stacks
 * (`SettingRow` `wide`) does so by the group's width, not the window's.
 */
export function SettingGroup({
  title,
  picker,
  more,
  children,
}: {
  title: string
  picker?: ReactNode
  more?: ReactNode
  children: ReactNode
}) {
  const titleId = useId()
  return (
    <section aria-labelledby={titleId} className="flex flex-col gap-1.5">
      <h2 id={titleId} className={cn(ink.eyebrow, 'px-1')}>
        {title}
      </h2>
      <div className={cn(look.list, '@container flex flex-col')}>
        {picker}
        {children}
        {more}
      </div>
    </section>
  )
}

/** What a group's More row says it holds: "More: " and its rows' labels (a capitalised word lower-cased, a name
 *  such as "MCP" or "Claude Code" kept), the first `max` of them, then an ellipsis. */
export function moreSummary(labels: string[], max = 3): string {
  const words = labels.map((label) =>
    /^[A-Z][a-z]/.test(label) && !/ [A-Z]/.test(label) ? label[0].toLowerCase() + label.slice(1) : label,
  )
  const shown = words.slice(0, max).join(', ')
  return `More: ${shown}${words.length > max ? ', …' : ''}`
}

/**
 * The last row of a `SettingGroup`: a row-wide button saying what it holds (`moreSummary` of `labels`), that
 * folds the rows under it open or shut (`Fold`: their height eases, nothing under reduced motion). Shut at first
 * unless `defaultOpen` (a search that lands on a row in it).
 */
export function SettingMore({ labels, defaultOpen = false, children }: { labels: string[]; defaultOpen?: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(defaultOpen)
  const bodyId = useId()
  return (
    <div className={look.rows}>
      <Button
        variant="plain"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen(!open)}
        className={cn(ink.quiet, 'flex w-full items-center justify-between gap-2 px-3 py-2 text-left', TOUCH_MIN_HEIGHT)}
      >
        <span className="min-w-0 truncate">{moreSummary(labels)}</span>
        <Chevron vertical quiet open={open} className="size-4 shrink-0" />
      </Button>
      <div id={bodyId}>
        <Fold open={open}>
          <div className={cn(look.rows, 'flex flex-col')}>{children}</div>
        </Fold>
      </div>
    </div>
  )
}
