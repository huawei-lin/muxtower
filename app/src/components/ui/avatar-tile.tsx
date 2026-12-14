import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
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
 * along its bottom edge (`bar`). With a bar it is a target of its own inside the row's link, never focusable
 * (nothing inside a link is): named by the bar's label, and a press on it is told apart from the row's
 * (`data-avatar-target`, `isAvatarPress`), so the row can hand it on; the keyboard reaches the same through
 * the row's menu. Without one it is a picture, part of the row.
 */
export function AvatarTile({ children, corner, bar }: { children: ReactNode; corner?: ReactNode; bar?: TileBar | null }) {
  return (
    <span data-avatar="" className="relative size-10 shrink-0">
      <span
        role={bar ? 'img' : undefined}
        aria-label={bar?.label}
        title={bar?.label}
        data-avatar-target={bar ? '' : undefined}
        className={cn(
          'relative flex size-10 items-center justify-center overflow-hidden rounded-md bg-surface-muted text-fg transition-colors group-hover/row:bg-border group-focus-visible/row:bg-border [&_svg]:size-4',
          bar && 'cursor-pointer',
        )}
      >
        {children}
        {bar ? (
          <span aria-hidden data-tile-bar="" className="absolute inset-x-0 bottom-0 h-[5px] bg-fg-muted/20">
            <span className={cn('block h-full', FILL[bar.tone ?? 'normal'])} style={{ width: `${clamp(bar.value)}%` }} />
          </span>
        ) : null}
      </span>
      {corner ? <span className="absolute -top-[3px] -right-[3px]">{corner}</span> : null}
    </span>
  )
}

/** Whether a press landed on an `AvatarTile` that takes presses of its own (one with a bar, inside a row's link). */
export const isAvatarPress = (target: EventTarget | null) => target instanceof Element && target.closest('[data-avatar-target]') !== null
