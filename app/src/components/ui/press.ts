import { usePress } from '@react-aria/interactions'
import { useEffect, useRef, type DOMAttributes, type PointerEvent, type SyntheticEvent } from 'react'

/** Still this long, a held key starts repeating (a tap sends it once, on release). */
export const HOLD_MS = 350
/** A mouse resting this long on something with a tip or a hover popover opens it (the avatar's tip, `Popover hover`). */
export const TIP_HOVER_MS = 500
/** How long a mouse may be off both a hover-opened popover and its trigger before it closes: time to cross the gap. */
export const HOVER_LEAVE_MS = 250
export const REPEAT_MS = 110
/** Moved further than this, a press is a scroll or a drag: nothing is sent. */
export const MOVE_PX = 10

/** A key that is pressed, not touched: React Aria's press (`usePress`). A tap sends it once on release, a
 *  scroll starting on it (the browser cancels the press) or a finger that moves sends nothing, and held
 *  still for HOLD_MS it repeats (`repeat`) until let go. The keyboard (Enter, Space) sends it too. Never
 *  takes the focus, so a phone's keyboard stays as it is. */
export function useRepeatPress(fire: () => void, repeat: boolean): DOMAttributes<HTMLElement> {
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const held = useRef(false)
  const moved = useRef(false)
  const from = useRef<{ x: number; y: number } | null>(null)
  const latest = useRef(fire)
  latest.current = fire
  const stop = () => clearTimeout(timer.current)
  useEffect(() => stop, [])

  const { pressProps } = usePress({
    preventFocusOnPress: true,
    onPressStart: () => {
      held.current = moved.current = false
      if (!repeat) return
      const again = (delay: number) => {
        timer.current = setTimeout(() => {
          if (moved.current) return
          held.current = true
          latest.current()
          again(REPEAT_MS)
        }, delay)
      }
      again(HOLD_MS)
    },
    onPressEnd: () => {
      stop()
      from.current = null
    },
    onPress: () => {
      if (!held.current && !moved.current) latest.current()
    },
  })
  return {
    ...pressProps,
    onPointerDown: (e) => {
      from.current = { x: e.clientX, y: e.clientY }
      pressProps.onPointerDown?.(e)
    },
    onPointerMove: (e) => {
      pressProps.onPointerMove?.(e)
      const start = from.current
      if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > MOVE_PX) {
        moved.current = true // a scroll or a drag, not a press: nothing more is sent
        stop()
      }
    },
  }
}

/** A finger held still on something for `ms` (a mouse has its right click): `onHold` with where it was
 *  held. Moving (a scroll) or the browser cancelling the gesture lets it go; nothing happens on touch-down.
 *  `held()` says whether the last press was a hold, so the click it ends with can be let go. */
export function useHold(ms: number, onHold: (x: number, y: number) => void) {
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const from = useRef<{ x: number; y: number } | null>(null)
  const was = useRef(false)
  const latest = useRef(onHold)
  latest.current = onHold
  const stop = () => {
    clearTimeout(timer.current)
    from.current = null
  }
  useEffect(() => () => clearTimeout(timer.current), [])
  return {
    held: () => was.current,
    release: () => void (was.current = false),
    props: {
      onPointerDown: (e: PointerEvent) => {
        if (e.pointerType === 'mouse') return
        was.current = false
        const { clientX: x, clientY: y } = e
        from.current = { x, y }
        clearTimeout(timer.current)
        timer.current = setTimeout(() => {
          was.current = true
          from.current = null
          latest.current(x, y)
        }, ms)
      },
      onPointerMove: (e: PointerEvent) => {
        const start = from.current
        if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > MOVE_PX) stop() // a scroll
      },
      onPointerUp: stop,
      onPointerCancel: stop,
    },
  }
}

/** How long something opened by a held finger stays open (`useHeldOpen`: a row's mark, a cut field). */
export const HELD_OPEN_MS = 2500

/** Something in a row that a held finger opens (a mark into its words, a cut field in full), the way a mouse
 *  opens it by pointing: `open` after `HOLD_MS` held still, `close` `HELD_OPEN_MS` later. `open` returns false
 *  when there was nothing to open (a field that is not cut): the hold is then not its own, and the long press
 *  goes on to the row (its menu, from `contextmenu`). When it opened something, the hold is its own: the click
 *  it ends with and the long-press menu go no further (the row's link, its menu); a plain tap or click is the
 *  row's. Spread `props` on the element; give it `select-none` and `[-webkit-touch-callout:none]` too, or the
 *  hold selects its text. */
export function useHeldOpen(open: () => boolean | void, close: () => void) {
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const shut = useRef(close)
  shut.current = close
  const opened = useRef(false)
  useEffect(() => () => clearTimeout(timer.current), [])
  const hold = useHold(HOLD_MS, () => {
    opened.current = open() !== false
    if (!opened.current) return
    clearTimeout(timer.current)
    timer.current = setTimeout(() => shut.current(), HELD_OPEN_MS)
  })
  const swallow = (e: SyntheticEvent) => {
    if (!hold.held() || !opened.current) return
    e.preventDefault()
    e.stopPropagation()
  }
  return {
    ...hold.props,
    onClickCapture: swallow,
    onContextMenu: swallow, // the browser's long-press menu, and the row's
    onPointerDown: (e: PointerEvent) => {
      hold.release()
      hold.props.onPointerDown(e)
    },
  }
}

/** A card that takes a tap or a swipe, decided on release: `onTap` (moved under MOVE_PX), or `onSwipe`
 *  (past `swipePx` sideways or down) with how far. A press on a button inside it is that button's, and a
 *  gesture the browser cancels (a scroll) is neither. */
export function useTapOrSwipe(swipePx: number, on: { tap: () => void; swipe: () => void }) {
  const from = useRef<{ x: number; y: number } | null>(null)
  return {
    onPointerDown: (e: PointerEvent) => {
      from.current = (e.target as Element).closest('button') ? null : { x: e.clientX, y: e.clientY }
    },
    onPointerUp: (e: PointerEvent) => {
      const start = from.current
      from.current = null
      if (!start) return
      const dx = e.clientX - start.x
      const dy = e.clientY - start.y
      if (Math.abs(dx) > swipePx || dy > swipePx) on.swipe()
      else if (Math.abs(dx) < MOVE_PX && Math.abs(dy) < MOVE_PX) on.tap()
    },
    onPointerCancel: () => void (from.current = null),
  }
}
