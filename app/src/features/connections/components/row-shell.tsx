import { useId, type ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button, TOUCH_MIN_HEIGHT } from '@/components/ui/button'
import { Fold } from '@/components/ui/fold'
import { Chevron } from '@/components/ui/indicators'
import { ink } from '@/components/ui/intents'
import { StatusDot } from '@/components/ui/status-dot'
import type { Verdict } from '../model/judge'
import { VERDICT } from '../model/words'

/** A row of the list: a dot, the computer's name, its path in a few words and its badge; a row with details is a
 *  button that opens them in place. No `verdict`: nothing is known of its path, and `sub` says why. */
export function RowShell({
  name,
  sub,
  verdict,
  failed = false,
  open,
  onOpenChange,
  children,
}: {
  name: string
  sub: string
  verdict?: Verdict
  /** No answer, or this device was removed: the dot says so. */
  failed?: boolean
  open?: boolean
  onOpenChange?: (open: boolean) => void
  children?: ReactNode
}) {
  const bodyId = useId()
  const words = verdict ? VERDICT[verdict] : null
  const head = (
    <>
      <StatusDot tone={words?.dot ?? (failed ? 'error' : 'idle')} label={words?.text ?? sub} />
      <span className="flex min-w-0 flex-1 flex-col">
        <span className={`${ink.strong} break-words`}>{name}</span>
        <span className={ink.meta}>{sub}</span>
      </span>
      {words ? <Badge tone={words.badge}>{words.text}</Badge> : null}
    </>
  )
  if (!children)
    return (
      <li className="flex items-center gap-3 px-3 py-2" data-connection={name} data-verdict={verdict}>
        {head}
      </li>
    )
  return (
    <li className="flex flex-col" data-connection={name} data-verdict={verdict}>
      <Button
        variant="plain"
        aria-expanded={open ?? false}
        aria-controls={bodyId}
        onClick={() => onOpenChange?.(!open)}
        className={`flex w-full min-w-0 items-center gap-3 px-3 py-2 text-left ${TOUCH_MIN_HEIGHT}`}
      >
        {head}
        <Chevron vertical quiet open={open ?? false} className="size-4" />
      </Button>
      <div id={bodyId}>
        <Fold open={open ?? false}>
          <div className="px-3 pb-3">{children}</div>
        </Fold>
      </div>
    </li>
  )
}
