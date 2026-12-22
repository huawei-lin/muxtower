import { useCallback, useEffect, useMemo, useRef, type MouseEvent, type RefObject } from 'react'

/**
 * The open session's row (`selectedKey`) comes into view when it changes (a click, Back or Forward, a key, a
 * notification), once per selection and as soon as its row is drawn (the list may still be loading); only when it is
 * off screen (`nearest`: no jump when it already shows), a sticky header's room kept above it (the row's scroll margin).
 *
 * Not when the reader used the list after the click that opened it: the selection comes only once the session's page
 * has loaded, and by then they may have scrolled on or opened a menu, which a jump back would take from under them.
 * `watch` goes on the list's root, to know of both.
 */
export function useRowInView(root: RefObject<HTMLElement | null>, selectedKey: string | undefined) {
  const shown = useRef<string | undefined>(undefined)
  const last = useRef(selectedKey)
  /** The row clicked last, and whether the list was used since; until its session is the open one, or another is. */
  const opening = useRef<{ key: string; used: boolean } | null>(null)

  useEffect(() => {
    if (last.current !== selectedKey) {
      last.current = selectedKey
      // Another session opened instead (its row listed or not): the click is over, and says nothing of a later opening.
      if (opening.current?.key !== selectedKey) opening.current = null
    }
    if (!selectedKey || shown.current === selectedKey) return
    const row = root.current?.querySelector<HTMLElement>(`[data-row="${selectedKey.replace(/["\\]/g, '\\$&')}"]`)
    if (!row) return
    shown.current = selectedKey
    const left = opening.current?.key === selectedKey && opening.current.used
    opening.current = null
    if (!left) row.scrollIntoView?.({ block: 'nearest' })
  })

  const used = useCallback(() => {
    if (opening.current) opening.current.used = true
  }, [])
  return useMemo(
    () => ({
      onClickCapture: (e: MouseEvent) => {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return // opened elsewhere
        const row = (e.target as Element).closest('[data-row-link]')?.closest<HTMLElement>('[data-row]')
        if (row) opening.current = { key: row.dataset.row!, used: false }
      },
      onPointerDownCapture: used,
      onKeyDownCapture: used,
      onWheelCapture: used,
      onTouchMoveCapture: used,
    }),
    [used],
  )
}
