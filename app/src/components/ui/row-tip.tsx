import { autoUpdate, computePosition, flip, hide, offset, shift } from '@floating-ui/dom'
import { useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'

/** A visual copy of a row's details, outside the swipe tray's clip. Unlike Popover, it never
 *  takes focus or presses from the row or the rows below it. Mount only while shown. */
export function RowTip({
  anchor,
  kind,
  children,
}: {
  anchor: RefObject<HTMLElement | null>
  kind: 'marks' | 'avatar'
  children: ReactNode
}) {
  const card = useRef<HTMLSpanElement>(null)
  useLayoutEffect(() => {
    const target = anchor.current
    const tip = card.current
    if (!target || !tip) return
    return autoUpdate(target, tip, async () => {
      const { x, y, middlewareData } = await computePosition(target, tip, {
        strategy: 'fixed',
        placement: kind === 'marks' ? 'bottom-end' : 'bottom-start',
        middleware: [offset(4), flip({ padding: 8 }), shift({ padding: 8 }), hide()],
      })
      // The focused row can scroll out of its pane without losing focus.
      Object.assign(tip.style, { left: `${x}px`, top: `${y}px`, visibility: middlewareData.hide?.referenceHidden ? 'hidden' : 'visible' })
    })
  }, [anchor, kind])

  return createPortal(
    <span
      ref={card}
      aria-hidden
      inert
      data-mark-card={kind === 'marks' ? '' : undefined}
      data-avatar-tip={kind === 'avatar' ? '' : undefined}
      className="pointer-events-none invisible fixed z-[70] flex w-max max-w-[calc(100vw-16px)] flex-col gap-1 rounded-md bg-surface px-2 py-1.5 text-xs font-medium text-fg shadow-card ring-1 ring-border"
    >
      {children}
    </span>,
    document.body,
  )
}
