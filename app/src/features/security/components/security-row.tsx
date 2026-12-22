import { Link } from '@tanstack/react-router'
import { Check, ChevronRight, MoreHorizontal, RotateCcw, ShieldAlert, ShieldCheck, Trash2 } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ink, listItem, look } from '@/components/ui/intents'
import type { IncidentSummary, InboxItem } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { ago, clockOn } from '@/lib/time'
import { useNow } from '@/lib/use-now'
import { addressText, count, counted, headline, peakText, sourceOf } from '../model/words'
import { HISTORY_PAGE } from '../model/where'

/** What the row does to its Todo item (the list that holds it does it, as for any item). */
export interface SecurityRowActions {
  done: (item: InboxItem, done: boolean) => void
  remove: (item: InboxItem) => void
}

/** "updated 4m ago", "updated just now". */
const updated = (at: string, now: number) => {
  const a = ago(at, now)
  return a === 'now' ? 'updated just now' : `updated ${a} ago`
}

/** Its second line: where (a joined computer's), since when, its peak, the whole count, how fresh. */
function metaOf(item: InboxItem, s: IncidentSummary, now: number): string {
  const at = new Date(now)
  const where = s.daemon ? [`On ${s.daemon}`] : []
  if (s.closed_at)
    return [
      ...where,
      `${clockOn(new Date(s.opened_at), at)} to ${clockOn(new Date(s.last_at), at)}`,
      `peak ${peakText(s, at)}`,
      `ended ${clockOn(new Date(s.closed_at), at)}`,
    ].join(' · ')
  return [
    ...where,
    `Open since ${clockOn(new Date(s.opened_at), at)}`,
    `peak ${peakText(s, at)}`,
    `${count(s.attempts)} in all`,
    updated(item.updated_at, now),
  ].join(' · ')
}

/** The addresses it came from, most attempts first, each with its count and how it is known; then how many more. */
function Addresses({ s }: { s: IncidentSummary }) {
  const more = s.addresses_distinct - s.addresses.length
  return (
    <ul aria-label="Addresses" className="flex flex-wrap gap-1">
      {s.addresses.map((a) => (
        <li key={a.address} className={cn(look.tag, 'max-w-full break-words')} data-address={a.address}>
          {addressText(a)} × {count(a.attempts)} · {sourceOf(a)}
        </li>
      ))}
      {more > 0 || s.addresses_capped ? (
        <li className={cn(look.tag, 'max-w-full')}>
          {s.addresses_capped ? `and more (over ${count(s.addresses_distinct)})` : `and ${counted(more, 'more', 'more')}`}
        </li>
      ) : null}
    </ul>
  )
}

/** Its "⋯": Done (or Not done), Delete: how the owner dismisses it, as any item. */
function RowMenu({ item, actions }: { item: InboxItem; actions: SecurityRowActions }) {
  const done = item.status === 'done'
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label="More for this incident" title="More">
          <MoreHorizontal />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem icon={done ? RotateCcw : Check} onSelect={() => actions.done(item, !done)}>
          {done ? 'Not done' : 'Done'}
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem icon={Trash2} tone="danger" onSelect={() => actions.remove(item)}>
          Delete
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** History › for this incident: beside the row from `sm`, under its addresses on a phone (the words keep the
 *  room). Only one shows at a width; the other is not drawn (`hidden`), so it is one link to assistive tech. */
function HistoryLink({ incident, phone = false }: { incident: number; phone?: boolean }) {
  return (
    <Button
      asChild
      variant={phone ? 'link' : 'ghost'}
      size={phone ? 'xs' : 'sm'}
      className={phone ? 'self-start sm:hidden' : 'hidden sm:inline-flex'}
    >
      <Link to={HISTORY_PAGE.to} params={HISTORY_PAGE.params} search={{ incident }}>
        History
        <ChevronRight aria-hidden />
      </Link>
    </Button>
  )
}

/**
 * A security incident's Todo item (one that carries `security`), a row of its own: a shield, how many failed
 * sign-ins in the last hour (or, ended, in all), since when and its peak, the addresses with their counts and how
 * each is known, and History. The daemon rewrites it in place as it counts. A joined computer's incident names
 * that computer; its history is kept there, so it has no link here.
 */
export function SecurityRow({
  item,
  actions,
  focused = false,
}: {
  item: InboxItem & { security: IncidentSummary }
  actions: SecurityRowActions
  focused?: boolean
}) {
  const now = useNow(30_000) // "updated 4m ago" moves on
  const s = item.security
  const ended = Boolean(s.closed_at)
  const done = item.status === 'done'
  const history = !s.daemon
  const node = useRef<HTMLLIElement | null>(null)
  useEffect(() => {
    if (focused) node.current?.scrollIntoView?.({ block: 'center' })
  }, [focused])
  const Shield = ended ? ShieldCheck : ShieldAlert
  return (
    <li
      ref={node}
      data-item={item.id}
      data-security={ended ? 'ended' : 'open'}
      aria-current={focused || undefined}
      aria-label={`Security incident: ${headline(s)}`}
    >
      <div className={cn('flex items-start gap-3 py-2 pr-2 pl-4 sm:pr-3 sm:pl-6', listItem({ dim: done || ended, selected: focused }))}>
        <div className="flex h-8 items-center">
          <Shield aria-hidden className={cn(ended ? ink.quiet : ink.danger, 'size-5')} />
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-1 py-1">
          <p className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className={cn(ink.strong, 'min-w-0 break-words')}>{headline(s)}</span>
            {ended ? <Badge>Ended</Badge> : null}
          </p>
          <span className={cn(ink.meta, 'break-words')}>{metaOf(item, s, now)}</span>
          <Addresses s={s} />
          {s.daemon ? <span className={ink.meta}>Its history is kept on {s.daemon}.</span> : null}
          {history ? <HistoryLink incident={s.incident_id} phone /> : null}
        </div>
        <div className="flex items-center gap-1">
          {history ? <HistoryLink incident={s.incident_id} /> : null}
          <RowMenu item={item} actions={actions} />
        </div>
      </div>
    </li>
  )
}

/** Whether a Todo item is a security incident's (and so drawn by `SecurityRow`). */
export const isSecurityItem = (item: InboxItem): item is InboxItem & { security: IncidentSummary } => Boolean(item.security)
