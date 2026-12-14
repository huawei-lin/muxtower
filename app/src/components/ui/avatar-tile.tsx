import type { MouseEvent, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'
import type { MeterTone } from './meter'

const FILL: Record<MeterTone, string> = { normal: 'bg-fg-muted', warning: 'bg-state-permission-mark', danger: 'bg-danger' }

const clamp = (value: number) => Math.min(100, Math.max(0, value))

/** How full something is, as a bar along a tile's bottom edge (5 px). */
export interface TileBar {
  value: number
  tone?: MeterTone
  /** What a press on the tile opens says so ("Context 86% of 400k"): the tile's name then. */
  label: string
}

/**
 * A square tile at the start of a list row (40 px, a muted ground), holding a 16 px mark (`children`: what
 * the row is), with a small mark on its top-right corner (`corner`: a `StatusSquare`) and, when given, a bar
 * along its bottom edge (`bar`). With a bar it is a button of its own (`onPress`, named by the bar's label),
 * pressed apart from the row around it (a link: its click goes no further); without one it is a picture,
 * part of the row.
 */
export function AvatarTile({
  children,
  corner,
  bar,
  onPress,
}: {
  children: ReactNode
  corner?: ReactNode
  bar?: TileBar | null
  onPress?: () => void
}) {
  const tile = (
    <span
      className={cn(
        'relative flex size-10 items-center justify-center overflow-hidden rounded-md bg-surface-muted text-fg transition-colors group-hover/row:bg-border group-focus-visible/row:bg-border [&_svg]:size-4',
      )}
    >
      {children}
      {bar ? (
        <span aria-hidden data-tile-bar="" className="absolute inset-x-0 bottom-0 h-[5px] bg-fg-muted/20">
          <span className={cn('block h-full', FILL[bar.tone ?? 'normal'])} style={{ width: `${clamp(bar.value)}%` }} />
        </span>
      ) : null}
    </span>
  )
  const mark = corner ? <span className="absolute -top-[3px] -right-[3px]">{corner}</span> : null
  if (!bar)
    return (
      <span data-avatar="" className="relative size-10 shrink-0">
        {tile}
        {mark}
      </span>
    )
  const press = (e: MouseEvent) => {
    // Inside the row's link: this press is the tile's, never the row's.
    e.preventDefault()
    e.stopPropagation()
    onPress?.()
  }
  return (
    <span data-avatar="" className="relative size-10 shrink-0">
      <Button
        variant="plain"
        aria-label={bar.label}
        title={bar.label}
        data-avatar-target=""
        className="block size-10 rounded-md"
        onClick={press}
      >
        {tile}
      </Button>
      {mark}
    </span>
  )
}
