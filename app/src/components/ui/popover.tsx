import * as PopoverPrimitive from '@radix-ui/react-popover'
import { useEffect, useRef, useState, type MouseEvent, type PointerEvent, type ReactElement, type ReactNode } from 'react'
import { useMediaQuery } from '@/lib/use-media-query'
import { TIP_HOVER_MS } from './avatar-tile'
import { Dialog, DialogContent, DialogTrigger } from './dialog'
import { SHEET_QUERY } from './dropdown-menu'
import { HOLD_MS, useHold } from './press'

/** How long a mouse may be off both the trigger and the popover a hover opened before it closes: time to cross the gap. */
export const HOVER_LEAVE_MS = 250

/** A panel of details opened from a button (`trigger`, an element that takes a ref: a `Button`): on a
 *  desktop a popover beside it (Radix: Esc, a click outside or the trigger again close it; at most 24rem
 *  wide, as tall as the room there, scrolling inside); where a menu opens as a sheet (`SHEET_QUERY`: a
 *  phone) the same content as a bottom sheet with its title and a close button. Not `DropdownMenu`: what
 *  it holds is read (and copied from), not picked.
 *
 *  `hover`: it also opens as the avatar tip does, while a mouse rests on the trigger (`TIP_HOVER_MS`; the
 *  keyboard's focus stays where it was) and closes once the mouse has left both it and the popover
 *  (`HOVER_LEAVE_MS`); a click while hover-opened keeps it open (it is then as if clicked open). A finger held on
 *  it (`HOLD_MS`) opens it too, its click and long-press menu going no further. */
export function Popover({
  trigger,
  title,
  children,
  hover = false,
  align = 'start',
}: {
  trigger: ReactElement
  title: string
  children: ReactNode
  hover?: boolean
  align?: 'start' | 'end'
}) {
  const sheet = useMediaQuery(SHEET_QUERY)
  const [open, setOpen] = useState(false)
  /** How it was opened: a hover closes on leave; anything else stays until dismissed. */
  const by = useRef<'hover' | 'press'>('press')
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  const hold = useHold(HOLD_MS, () => {
    by.current = 'press'
    setOpen(true)
  })
  const change = (next: boolean) => {
    clearTimeout(timer.current)
    by.current = 'press'
    setOpen(next)
  }
  const later = (fn: () => void, ms: number) => {
    clearTimeout(timer.current)
    timer.current = setTimeout(fn, ms)
  }
  const enter = (e: PointerEvent) => {
    if (e.pointerType !== 'mouse') return
    if (open) clearTimeout(timer.current)
    else
      later(() => {
        by.current = 'hover'
        setOpen(true)
      }, TIP_HOVER_MS)
  }
  const leave = (e: PointerEvent) => {
    if (e.pointerType !== 'mouse') return
    if (!open) clearTimeout(timer.current)
    else if (by.current === 'hover') later(() => setOpen(false), HOVER_LEAVE_MS)
  }
  const swallow = (e: MouseEvent) => {
    if (!hold.held()) return
    e.preventDefault() // the trigger's own toggle, the browser's long-press menu
    e.stopPropagation()
  }
  /** A finger's hold, its click and long-press menu swallowed; any new press starts afresh. */
  const holdProps = {
    ...hold.props,
    onPointerDown: (e: PointerEvent) => {
      hold.release()
      hold.props.onPointerDown(e)
    },
    onClickCapture: swallow,
    onContextMenu: swallow,
  }
  const triggerProps = hover
    ? {
        ...holdProps,
        onPointerEnter: enter,
        onPointerLeave: leave,
        // Hover-opened, a click keeps it (Radix would toggle it shut): it is now open as if clicked.
        onClick: (e: MouseEvent) => {
          if (!open || by.current !== 'hover') return
          e.preventDefault()
          clearTimeout(timer.current)
          by.current = 'press'
        },
      }
    : {}
  if (sheet)
    return (
      <Dialog open={open} onOpenChange={change}>
        <DialogTrigger asChild {...(hover ? holdProps : {})}>
          {trigger}
        </DialogTrigger>
        <DialogContent title={title}>{children}</DialogContent>
      </Dialog>
    )
  return (
    <PopoverPrimitive.Root open={open} onOpenChange={change}>
      <PopoverPrimitive.Trigger asChild {...triggerProps}>
        {trigger}
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          sideOffset={6}
          align={align}
          collisionPadding={8}
          aria-label={title}
          // Opened by a resting mouse, the keyboard's focus stays where it was.
          onOpenAutoFocus={(e) => {
            if (by.current === 'hover') e.preventDefault()
          }}
          onPointerEnter={hover ? enter : undefined}
          onPointerLeave={hover ? leave : undefined}
          className="z-[90] flex max-h-[min(var(--radix-popover-content-available-height),36rem)] w-96 max-w-[calc(100vw-16px)] flex-col gap-2 overflow-y-auto rounded-md border border-border bg-surface p-3 shadow-card"
        >
          <h2 className="text-sm font-semibold">{title}</h2>
          {children}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}
