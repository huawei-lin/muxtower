import { useEffect, useRef, useState } from 'react'
import { cn } from '@/lib/cn'
import { textRole } from './styles'

/** How long a mouse rests on a mark before it shows its whole time. */
const REST_MS = 350

/** A time across a conversation: a new day (`day`, between rules: "Yesterday · 21:14") or, quieter, the
 *  time after a pause ("14:32"). Small and muted, in the gap between messages. Not `Divider`: it says
 *  something, and a screen reader reads it. With `full`, it opens in place to the whole time it stands for
 *  ("Tue, Dec 1, 2026, 10:45:12"; made only then): a mouse resting on it or a tap (a phone);
 *  the mouse leaving, a tap again or Escape put the short one back. Only its text widens. */
export function TimeDivider({ label, day = false, full }: { label: string; day?: boolean; full?: () => string }) {
  const [open, setOpen] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const pointer = useRef('')
  useEffect(() => () => clearTimeout(timer.current), [])
  useEffect(() => {
    if (!open) return
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [open])
  const text = open && full ? full() || label : label
  return (
    <div className={cn('flex items-center gap-3 tabular-nums', textRole.meta)} data-time-divider={day ? 'day' : 'gap'}>
      <span aria-hidden className={cn('h-px flex-1', day && 'bg-border')} />
      {full ? (
        <span
          className={cn(day && 'font-medium')}
          data-open={open || undefined}
          onPointerDown={(e) => (pointer.current = e.pointerType)}
          onPointerEnter={(e) => {
            if (e.pointerType !== 'mouse') return
            clearTimeout(timer.current)
            timer.current = setTimeout(() => setOpen(true), REST_MS)
          }}
          onPointerLeave={(e) => {
            if (e.pointerType !== 'mouse') return
            clearTimeout(timer.current)
            setOpen(false)
          }}
          onClick={() => pointer.current !== 'mouse' && setOpen((o) => !o)}
        >
          {text}
        </span>
      ) : (
        <span className={cn(day && 'font-medium')}>{label}</span>
      )}
      <span aria-hidden className={cn('h-px flex-1', day && 'bg-border')} />
    </div>
  )
}
