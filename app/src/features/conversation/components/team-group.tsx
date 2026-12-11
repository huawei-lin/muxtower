// A run of team traffic folded into one row (`model/team.ts`): its header, which opens and closes it, and
// a teammate's message inside it, said as from them.
import { Users } from 'lucide-react'
import { memo } from 'react'
import { Button } from '@/components/ui/button'
import { Clamp } from '@/components/ui/clamp'
import { Chevron, Spinner } from '@/components/ui/indicators'
import { found, ink } from '@/components/ui/intents'
import type { ConversationItem } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { senderOf, teamBody, teamLine, teamTitle, type TeamGroup } from '../model/team'

/** "3 messages · muxtower, docs", and under it, quiet, when and the first words of its first and last
 *  messages ("in progress" while it goes on). A tap opens it in place, and closes it again. */
export const TeamGroupRow = memo(function TeamGroupRow({
  group,
  open,
  inProgress,
  onToggle,
}: {
  group: TeamGroup
  open: boolean
  inProgress: boolean
  onToggle: (open: boolean) => void
}) {
  const line = teamLine(group, inProgress)
  return (
    <Button
      variant="plain"
      aria-expanded={open}
      data-team-group
      onClick={() => onToggle(!open)}
      className={`${ink.quietAction} flex w-full max-w-full items-start gap-2 text-left`}
    >
      {inProgress ? <Spinner className="mt-0.5 size-4" /> : <Users aria-hidden className="mt-0.5 size-4 shrink-0" />}
      <span className="flex min-w-0 flex-1 flex-col">
        <span className={cn(ink.strong, 'truncate')}>{teamTitle(group)}</span>
        {line ? <span className={cn(ink.meta, 'line-clamp-2')}>{line}</span> : null}
      </span>
      <Chevron open={open} className="mt-0.5 size-4 shrink-0" />
    </Button>
  )
})

/** A teammate's task or message, an event or a trigger's delivery inside an open group: "docs →" and their
 *  words, past muxtower's head. */
export const TeamPrompt = memo(function TeamPrompt({
  item,
  focused = false,
  opened = false,
  onToggle,
}: {
  item: ConversationItem
  focused?: boolean
  opened?: boolean
  onToggle?: (open: boolean) => void
}) {
  return (
    <div className={cn(ink.body, 'flex flex-col gap-0.5', found(focused))} data-team-prompt>
      <span className={ink.strong}>{senderOf(item)?.name ?? 'Teammate'} →</span>
      <div className={ink.quiet}>
        <Clamp key={String(focused)} lines={4} open={focused || opened} onToggle={onToggle}>
          {teamBody(item)}
        </Clamp>
      </div>
    </div>
  )
})
