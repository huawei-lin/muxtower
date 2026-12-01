import { cn } from '@/lib/cn'
import { textRole } from './styles'

/** A time across a conversation: a new day (`day`, between rules: "Yesterday · 21:14") or, quieter, the
 *  time after a pause ("14:32"). Small and muted, in the gap between messages. Not `Divider`: it says
 *  something, and a screen reader reads it. */
export function TimeDivider({ label, day = false }: { label: string; day?: boolean }) {
  return (
    <div className={cn('flex items-center gap-3 tabular-nums', textRole.meta)} data-time-divider={day ? 'day' : 'gap'}>
      <span aria-hidden className={cn('h-px flex-1', day && 'bg-border')} />
      <span className={cn(day && 'font-medium')}>{label}</span>
      <span aria-hidden className={cn('h-px flex-1', day && 'bg-border')} />
    </div>
  )
}
