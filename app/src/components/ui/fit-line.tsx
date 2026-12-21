import { useLayoutEffect, useRef, useState, type CSSProperties, type HTMLAttributes, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { innerWidth, naturalWidth } from './layout-width'
import { TruncatedTip } from './truncated'

/** One field of a `FitLine`, in the order it stands. */
export interface FitField {
  key: string
  /** Its text: one line, cut with an ellipsis where it has no room. */
  children: ReactNode
  /** Before the text (an icon), never cut. */
  icon?: ReactNode
  /** Its ink (an intent). */
  className?: string
  /** It stands at the line's end, past the free space, rather than after the field before it. */
  end?: boolean
}

/** How soon a field gives way as the line narrows, and how far: `least`, in rem, the width it keeps (its icon, a
 *  letter and the ellipsis). A line's table lists every field it may show, the first to give way first. */
export interface FitRank {
  key: string
  least: number
}

/** The fields' gap (`gap-2`), in rem: what a cap leaves for each field before it. */
const GAP = 0.5

/** The shrink factor of a field that gives way before the last, by how many give way after it before the
 *  last: each so much larger than the next that those after hardly move until it is at its least (flex
 *  shrinks by factor x width). The last field never shrinks at all (see `fitLayout`). */
const SHRINK = ['shrink-1000', 'shrink-1000000'] as const

export type FitMode = 'fit' | 'full' | 'gone'

/** How each field present is drawn: cut by its rank (`fit`); while one is shown in full (`revealed`), that one
 *  never shrinks (`full`) and the others leave the line to give it the room (`gone`). */
export function fitModes(keys: readonly string[], revealed: string | null): Record<string, FitMode> {
  const shown = revealed !== null && keys.includes(revealed)
  return Object.fromEntries(keys.map((k) => [k, !shown ? 'fit' : k === revealed ? 'full' : 'gone']))
}

/** Each field's layout while it fits, by its place in `ranks` among the fields present (one the table leaves
 *  out gives way last). Flex shrinks every shrinkable item a little, however far apart their factors (1/64 px of
 *  a role is enough for an ellipsis), so the field that gives way last never shrinks: it keeps its whole width,
 *  capped at the line less the least of each field before it, and is cut only by that cap. The others shrink,
 *  the first to give way by far the most, each down to its least. */
export function fitLayout(keys: readonly string[], ranks: readonly FitRank[]): Record<string, { className: string; style: CSSProperties }> {
  const rankOf = (key: string) => {
    const i = ranks.findIndex((r) => r.key === key)
    return i < 0 ? ranks.length : i
  }
  const least = (key: string) => ranks[rankOf(key)]?.least ?? 0
  const order = [...keys].sort((a, b) => rankOf(a) - rankOf(b))
  const last = order.at(-1)
  const kept = order.slice(0, -1).reduce((sum, key) => sum + least(key) + GAP, 0)
  return Object.fromEntries(
    order.map((key, i) =>
      key === last
        ? [key, { className: 'min-w-0 shrink-0', style: { maxWidth: kept ? `calc(100% - ${kept}rem)` : '100%' } }]
        : [key, { className: SHRINK[Math.min(order.length - 2 - i, SHRINK.length - 1)]!, style: { minWidth: `${least(key)}rem` } }],
    ),
  )
}

/** Whether a field's text is cut: the width it would take past the width it has, both unrounded. */
export function isCut(text: HTMLElement) {
  return naturalWidth(text) > innerWidth(text) + 0.01
}

/**
 * Fields on one line that never wraps or overflows: as room runs out each is cut with an ellipsis in the order
 * its table (`ranks`) says, down to the least it keeps (the last only once all the others are at theirs). A field that is cut shows in full while a mouse rests on
 * it (or it has the keyboard's focus, where it can take it), the others leaving the line meanwhile; it comes back
 * as it was when the pointer leaves; one too long even for the line to itself shows its whole text in a tip
 * too (`TruncatedTip`). A finger never reveals: the line keeps its cut layout. It is measured only as the
 * pointer arrives and once revealed, so nothing measured is kept for a late web font to make stale.
 */
export function FitLine({
  fields,
  ranks,
  className,
  ...rest
}: { fields: readonly FitField[]; ranks: readonly FitRank[] } & Omit<HTMLAttributes<HTMLDivElement>, 'children'>) {
  const [revealed, setRevealed] = useState<string | null>(null)
  const [tip, setTip] = useState<{ key: string; at: DOMRect } | null>(null)
  const line = useRef<HTMLDivElement>(null)
  const keys = fields.map((f) => f.key)
  const modes = fitModes(keys, revealed)
  const fit = fitLayout(keys, ranks)
  const textOf = (key: string) => line.current?.querySelector<HTMLElement>(`[data-field="${key}"] [data-fit-text]`) ?? null
  const reveal = (key: string) => {
    const text = textOf(key)
    if (text && isCut(text)) setRevealed(key)
  }
  // Revealed, and still cut with the line to itself: its words in a tip.
  useLayoutEffect(() => {
    const text = revealed === null ? null : textOf(revealed)
    setTip(revealed !== null && text && isCut(text) ? { key: revealed, at: text.getBoundingClientRect() } : null)
  }, [revealed])
  return (
    <div
      ref={line}
      data-fit-line
      className={cn('flex min-w-0 items-center gap-2 overflow-hidden', className)}
      onPointerLeave={() => setRevealed(null)}
      {...rest}
    >
      {fields.map((f) => {
        const mode = modes[f.key]
        return (
          <span
            key={f.key}
            data-field={f.key}
            data-gone={mode === 'gone' ? '' : undefined}
            data-revealed={mode === 'full' ? '' : undefined}
            style={mode === 'fit' ? fit[f.key]!.style : undefined}
            className={cn(
              'flex items-center gap-1',
              mode === 'fit' ? fit[f.key]!.className : mode === 'full' ? 'max-w-full min-w-0 shrink-0' : 'hidden',
              f.end && 'ml-auto',
              f.className,
            )}
            onPointerEnter={(e) => {
              if (e.pointerType === 'mouse') reveal(f.key)
            }}
            onPointerLeave={(e) => {
              if (e.pointerType === 'mouse') setRevealed(null)
            }}
            onFocus={() => reveal(f.key)}
            onBlur={() => setRevealed(null)}
          >
            {f.icon}
            <span data-fit-text className="min-w-0 truncate">
              {f.children}
            </span>
            {tip?.key === f.key ? <TruncatedTip at={tip.at}>{f.children}</TruncatedTip> : null}
          </span>
        )
      })}
    </div>
  )
}
