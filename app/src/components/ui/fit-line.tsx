import { useLayoutEffect, useRef, useState, type CSSProperties, type HTMLAttributes, type ReactNode } from 'react'
import { useHeldOpen } from './press'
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
  /** What it says in full, where that is more than `children` (a folder's whole path beside its name): shown
   *  in its place while it is revealed, and in a tip, without moving anything, where `children` is not cut. */
  whole?: ReactNode
}

/** How soon a field gives way as the line narrows, and how far: `least`, in rem, the width it keeps (its icon, a
 *  few letters and the ellipsis). Only rem: the last field's cap takes the others' leasts off in its own font, so a
 *  `ch` or `em` would be the wrong size there. A line's table lists every field it may show, the first to give
 *  way first. */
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

/** What is revealed: a field shown in full in the line (`inLine`, the others gone), or one only given its `whole`
 *  in a tip, the line as it was (its text not cut). */
type Revealed = { key: string; inLine: boolean }

/**
 * Fields on one line that never wraps or overflows: as room runs out each is cut with an ellipsis in the order
 * its table (`ranks`) says, down to the least it keeps (the last only once all the others are at theirs). A field
 * that is cut shows in full while a mouse rests on it, after a finger holds it (`useHeldOpen`, as a row's marks
 * open; then for `HELD_OPEN_MS`; a hold on a field not cut is the row's, its menu), or while it has the keyboard's focus (where it can take it), the others leaving
 * the line meanwhile; it comes back as it was when the pointer leaves; one too long even for the line to itself
 * shows its whole text in a tip too (`TruncatedTip`). In full it shows its `whole` where it has one; a field
 * that is not cut but has one shows it in a tip alone, nothing in the line moving. It is measured only as the
 * pointer arrives and once revealed, so nothing measured is kept for a late web font to make stale.
 */
export function FitLine({
  fields,
  ranks,
  className,
  ...rest
}: { fields: readonly FitField[]; ranks: readonly FitRank[] } & Omit<HTMLAttributes<HTMLDivElement>, 'children'>) {
  const [revealed, setRevealed] = useState<Revealed | null>(null)
  const [tip, setTip] = useState<{ key: string; at: DOMRect } | null>(null)
  const line = useRef<HTMLDivElement>(null)
  const keys = fields.map((f) => f.key)
  const modes = fitModes(keys, revealed?.inLine ? revealed.key : null)
  const fit = fitLayout(keys, ranks)
  const textOf = (key: string) => line.current?.querySelector<HTMLElement>(`[data-field="${key}"] [data-fit-text]`) ?? null
  /** Reveals a field if it can: in full when cut, else its `whole` in a tip (`tip`: not for a held finger, whose
   *  long press on a field with nothing cut is the row's, its menu). Whether it did. */
  const reveal = (key: string, tip = true) => {
    const text = textOf(key)
    if (!text) return false
    if (isCut(text)) setRevealed({ key, inLine: true })
    else if (tip && fields.find((f) => f.key === key)?.whole !== undefined) setRevealed({ key, inLine: false })
    else return false
    return true
  }
  const hide = () => setRevealed(null)
  // Revealed, and still cut with the line to itself, or given only its whole: its words in a tip.
  useLayoutEffect(() => {
    const text = revealed === null ? null : textOf(revealed.key)
    setTip(revealed !== null && text && (!revealed.inLine || isCut(text)) ? { key: revealed.key, at: text.getBoundingClientRect() } : null)
  }, [revealed])
  return (
    <div
      ref={line}
      data-fit-line
      className={cn('flex min-w-0 items-center gap-2 overflow-hidden', className)}
      onPointerLeave={(e) => {
        if (e.pointerType === 'mouse') hide() // a finger leaves as it lifts: what it held stays open a while
      }}
      {...rest}
    >
      {fields.map((f) => (
        <FitFieldView
          key={f.key}
          field={f}
          mode={modes[f.key]!}
          fit={fit[f.key]!}
          tip={tip?.key === f.key ? tip.at : null}
          reveal={(tip) => reveal(f.key, tip)}
          hide={hide}
        />
      ))}
    </div>
  )
}

/** One field of a `FitLine`, as its mode lays it out; it takes its own pointer, hold and focus. */
function FitFieldView({
  field: f,
  mode,
  fit,
  tip,
  reveal,
  hide,
}: {
  field: FitField
  mode: FitMode
  fit: { className: string; style: CSSProperties }
  tip: DOMRect | null
  reveal: (tip?: boolean) => boolean
  hide: () => void
}) {
  const hold = useHeldOpen(() => reveal(false), hide)
  return (
    <span
      data-field={f.key}
      data-gone={mode === 'gone' ? '' : undefined}
      data-revealed={mode === 'full' ? '' : undefined}
      style={mode === 'fit' ? fit.style : undefined}
      className={cn(
        'flex items-center gap-1 select-none [-webkit-touch-callout:none]',
        mode === 'fit' ? fit.className : mode === 'full' ? 'max-w-full min-w-0 shrink-0' : 'hidden',
        f.end && 'ml-auto',
        f.className,
      )}
      {...hold}
      onPointerEnter={(e) => {
        if (e.pointerType === 'mouse') reveal()
      }}
      onPointerLeave={(e) => {
        if (e.pointerType === 'mouse') hide()
      }}
      onFocus={() => reveal()}
      onBlur={hide}
    >
      {f.icon}
      {/* No target of its own: revealing swaps what is in it, and a press on an element gone by its release is no click. */}
      <span data-fit-text className="pointer-events-none min-w-0 truncate">
        {mode === 'full' ? (f.whole ?? f.children) : f.children}
      </span>
      {tip ? <TruncatedTip at={tip}>{f.whole ?? f.children}</TruncatedTip> : null}
    </span>
  )
}

/** A text whose start gives way before its end: `head` (what it shares with its neighbours) is cut first, from
 *  its start (an ellipsis, then as much of its end as fits), down to its ellipsis (`1em`, wider than the glyph),
 *  and only then `tail` (what tells it apart), at its end. For a field of a `FitLine`, or any box that cuts its
 *  text. Nothing is cut while it has room. */
/** A head's parts, each up to and with the separator that ends it ("acme-web-": "acme-", "web-"). */
const partsOf = (head: string) => head.match(/[^-_./\s]*(?:[-_./\s]+|$)/g)!.filter(Boolean)

export function CutHead({ head, tail }: { head: string; tail: string }) {
  if (!head) return <>{tail}</>
  return (
    <span data-cut-head="" className="flex min-w-0">
      {/* Right to left, so it is cut at its start and keeps its end beside the tail; each part is a box of its
          own, which an ellipsis hides whole: it is cut only at a separator ("…web-" + "logo"). The parts stand
          in reverse, as right to left lays them out; their words stay left to right, and a screen reader is
          given the head as written. */}
      <span data-head="" dir="rtl" aria-hidden className="min-w-[1em] truncate">
        {/* A line's first item is never hidden for its ellipsis: an empty one first, so every part can be. */}
        {'\u200b'}
        {partsOf(head)
          .reverse()
          .map((part, i) => (
            <span key={i} dir="ltr" className="inline-block">
              {part}
            </span>
          ))}
      </span>
      <span className="sr-only">{head}</span>
      <span data-tail="" className="max-w-[calc(100%-1em)] shrink-0 truncate">
        {tail}
      </span>
    </span>
  )
}
