import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import type { MeterTone } from './meter'
import { HOLD_MS, useHold } from './press'

/** A mouse resting this long on a tile with a tip opens it. */
export const TIP_HOVER_MS = 500
/** How long a tip opened by a held finger stays open. */
export const TIP_OPEN_MS = 4000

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
 *
 * `tip`, when given, opens in a small card under the tile, over what is below it (nothing moves): while a mouse
 * rests on it (`TIP_HOVER_MS`, gone on leave), or after a finger holds it (`HOLD_MS`, for `TIP_OPEN_MS`); that
 * hold's click and long-press menu go no further (the row's link, its menu), a plain tap is as without a tip.
 * Drawn only while open (it may keep a clock). Never focusable: the keyboard has the row's card.
 *
 * `accent`: a tile set apart from the rest of the list (the concierge): its ground the accent's soft tint, ringed in
 * the accent, its mark in the accent, so it stands out at rest, working or not, still drawn as its agent's mark.
 */
export function AvatarTile({
  children,
  corner,
  bar,
  tip,
  accent,
}: {
  children: ReactNode
  accent?: boolean
  corner?: ReactNode
  bar?: TileBar | null
  tip?: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  const hold = useHold(HOLD_MS, () => {
    setOpen(true)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setOpen(false), TIP_OPEN_MS)
  })
  const swallow = (e: MouseEvent) => {
    if (!hold.held()) return
    e.preventDefault() // the session, the usage, the browser's long-press menu and the row's
    e.stopPropagation()
  }
  const tipProps = tip
    ? {
        ...hold.props,
        onPointerDown: (e: React.PointerEvent) => {
          hold.release()
          hold.props.onPointerDown(e)
        },
        onPointerEnter: (e: React.PointerEvent) => {
          if (e.pointerType !== 'mouse') return
          clearTimeout(timer.current)
          timer.current = setTimeout(() => setOpen(true), TIP_HOVER_MS)
        },
        onPointerLeave: (e: React.PointerEvent) => {
          if (e.pointerType !== 'mouse') return
          clearTimeout(timer.current)
          setOpen(false)
        },
        onClickCapture: swallow,
        onContextMenu: swallow,
      }
    : {}
  return (
    <span data-avatar="" className={cn('relative size-10 shrink-0', tip && 'select-none [-webkit-touch-callout:none]')} {...tipProps}>
      <span
        role={bar ? 'img' : undefined}
        aria-label={bar?.label}
        title={tip ? undefined : bar?.label}
        data-avatar-target={bar ? '' : undefined}
        className={cn(
          'relative flex size-10 items-center justify-center overflow-hidden rounded-md bg-surface-muted text-fg transition-colors group-hover/row:bg-border group-focus-visible/row:bg-border [&_svg]:size-4',
          bar && 'cursor-pointer',
          accent &&
            'bg-accent-soft text-accent ring-1 ring-accent/40 ring-inset group-hover/row:bg-accent-soft group-focus-visible/row:bg-accent-soft',
        )}
        data-accent={accent ? '' : undefined}
      >
        {children}
        {bar ? (
          <span aria-hidden data-tile-bar="" className="absolute inset-x-0 bottom-0 h-[5px] bg-fg-muted/20">
            <span className={cn('block h-full', FILL[bar.tone ?? 'normal'])} style={{ width: `${clamp(bar.value)}%` }} />
          </span>
        ) : null}
      </span>
      {corner ? <span className="absolute -top-[3px] -right-[3px]">{corner}</span> : null}
      {tip && open ? (
        <span
          aria-hidden
          data-avatar-tip=""
          className="absolute top-full left-0 z-30 mt-1 flex w-max flex-col gap-1 rounded-md bg-surface px-2 py-1.5 text-xs font-medium whitespace-nowrap text-fg shadow-card ring-1 ring-border"
        >
          {tip}
        </span>
      ) : null}
    </span>
  )
}

/** Whether a press landed on an `AvatarTile` that takes presses of its own (one with a bar, inside a row's link). */
export const isAvatarPress = (target: EventTarget | null) => target instanceof Element && target.closest('[data-avatar-target]') !== null
