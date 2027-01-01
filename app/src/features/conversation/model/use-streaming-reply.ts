import { useEffect, useMemo, useRef, useState } from 'react'
import type { ConversationItem } from '@/lib/api/types'
import { formatTerminalProse, inspectStreamingReply, isReplyAlreadyInItems, stitchRawLines } from './streaming-reply'

/** Minimum gap between visual updates while streaming rapidly, avoiding layout thrash on long replies. */
const THROTTLE_MS = 150
/** Maximum time to keep a visible streaming reply after leaving `busy` while waiting for transcript confirmation. */
const IDLE_HANDOFF_MS = 3000

/**
 * Stabilizes live terminal-extracted streaming replies for `ConversationView`:
 * - stitches scrolled-off prefix lines across alt-screen viewport scrolling so long replies grow monotonically,
 * - holds the last extracted text across transient mid-redraw frames where the composer momentarily vanishes,
 * - throttles rapid chunk updates so long Markdown replies do not flicker or thrash virtualized measurements,
 * - keeps the text visible briefly across the `busy -> idle` transition until the confirmed transcript reply lands.
 */
export function useStreamingReply(
  busy: boolean,
  stale: boolean,
  ansi: string | undefined,
  items: readonly ConversationItem[],
  outgoing: readonly string[],
  disabled: boolean,
): string | null {
  const inspection = useMemo(() => {
    if (disabled || stale || !ansi) return { kind: 'none' as const }
    return inspectStreamingReply(ansi, items, outgoing)
  }, [disabled, stale, ansi, items, outgoing])

  const [shown, setShown] = useState<string | null>(null)
  const shownRef = useRef<string | null>(null)
  const rawLinesRef = useRef<string[]>([])
  const lastUpdateRef = useRef(0)
  const throttleTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const handoffTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  useEffect(() => {
    const commit = (next: string | null, rawLines: string[] = []) => {
      clearTimeout(throttleTimer.current)
      throttleTimer.current = undefined
      rawLinesRef.current = next ? rawLines : []
      if (shownRef.current === next) return
      shownRef.current = next
      lastUpdateRef.current = Date.now()
      setShown(next)
    }

    if (disabled || stale) {
      clearTimeout(handoffTimer.current)
      handoffTimer.current = undefined
      commit(null)
      return
    }

    if (busy) {
      clearTimeout(handoffTimer.current)
      handoffTimer.current = undefined
      if (inspection.kind === 'none') {
        commit(null)
        return
      }
      if (inspection.kind === 'composer_missing') {
        // Hold the current streaming text across a transient redraw frame unless it already landed in `items`.
        if (shownRef.current && isReplyAlreadyInItems(shownRef.current, items, outgoing)) commit(null)
        return
      }
      const stitched = stitchRawLines(rawLinesRef.current, inspection.rawLines)
      const nextText = stitched === inspection.rawLines ? inspection.text : formatTerminalProse(stitched)
      if (!nextText || isReplyAlreadyInItems(nextText, items, outgoing)) {
        commit(null)
        return
      }
      if (shownRef.current === nextText) {
        rawLinesRef.current = stitched
        return
      }
      const elapsed = Date.now() - lastUpdateRef.current
      if (shownRef.current === null || elapsed >= THROTTLE_MS) {
        commit(nextText, stitched)
      } else {
        clearTimeout(throttleTimer.current)
        throttleTimer.current = setTimeout(() => commit(nextText, stitched), THROTTLE_MS - elapsed)
      }
      return
    }

    // Left `busy`: seamlessly hold an already-displayed streaming reply until the confirmed transcript item arrives.
    if (!shownRef.current) return
    if (isReplyAlreadyInItems(shownRef.current, items, outgoing)) {
      clearTimeout(handoffTimer.current)
      handoffTimer.current = undefined
      commit(null)
      return
    }
    if (!handoffTimer.current) {
      handoffTimer.current = setTimeout(() => {
        handoffTimer.current = undefined
        commit(null)
      }, IDLE_HANDOFF_MS)
    }
  }, [busy, stale, disabled, inspection, items, outgoing])

  useEffect(
    () => () => {
      clearTimeout(throttleTimer.current)
      clearTimeout(handoffTimer.current)
    },
    [],
  )

  return shown
}
