// The arithmetic behind keeping a virtualised list's reader in place: pure, so it is tested without a layout.

/** The space between rows (and above the first, below the last): 12 px, as `gap-3`/`p-3`. A conversation's
 *  time card fits in it. */
export const ROW_GAP = 12

/** Within this of the end counts as at it (a fractional scrollTop). */
export const PINNED_SLACK = 1

/** A scroller's position: its scrollTop and its largest scrollTop then. */
export interface Place {
  top: number
  end: number
}

/**
 * How far the scroller moved since `known`, the position the virtualiser was last told or wrote, without it
 * being told: the reader (whose scroll event has not come yet) or this list's own write to the end. Not the
 * browser clamping a position to a shorter end (rows measured smaller there): that is no move of anyone's,
 * and the virtualiser retries a clamped write of its own.
 */
export function unreportedMove(known: Place | null, now: Place): number {
  if (!known || now.top === known.top) return 0
  if (now.end - now.top <= PINNED_SLACK && now.top < known.top) return 0
  return now.top - known.top
}

/**
 * How far from the end the reader is, from where they were last seen (`seen`) and where they are now.
 * Content can grow at the end before the scroll is read: until then, the reader could only scroll against
 * the end as it was.
 */
export function distanceFromEnd(seen: Place | null, now: Place): number {
  const gap = Math.max(0, now.end - now.top)
  return seen ? Math.min(gap, Math.abs(seen.end - now.top)) : gap
}

/**
 * The rows a jump to `index` needs measured before it is written: those within a view's height of it each
 * way (wherever it is aligned, the view lands among them, even at the list's edges), then `overscan` rows
 * more, which the virtualiser draws around the view. From the rows' sizes, measured or guessed: a jump
 * waits until all of them are measured, so it is written once, at their real sizes, and nothing moves
 * after it lands.
 */
export function rowsAround({
  index,
  count,
  sizeOf,
  view,
  gap = ROW_GAP,
  overscan = 0,
}: {
  index: number
  count: number
  sizeOf: (index: number) => number
  view: number
  gap?: number
  overscan?: number
}): [number, number] {
  let first = index
  for (let room = view; first > 0 && room > 0;) room -= sizeOf(--first) + gap
  let last = index
  for (let room = view; last < count - 1 && room > 0;) room -= sizeOf(++last) + gap
  return [Math.max(0, first - overscan), Math.min(count - 1, last + overscan)]
}

/**
 * The keys measured, kept to the list's: once they number more than twice its rows (rows gone since, an
 * open session's history moving on), only those of its current rows. Otherwise the same set.
 */
export function pruneMeasured(measured: Set<string>, count: number, keyOf: (index: number) => string): Set<string> {
  if (measured.size <= 2 * count) return measured
  const kept = new Set<string>()
  for (let i = 0; i < count; i++) {
    const key = keyOf(i)
    if (measured.has(key)) kept.add(key)
  }
  return kept
}
