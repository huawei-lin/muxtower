import { Link, useNavigate } from '@tanstack/react-router'
import { MessageSquareText } from 'lucide-react'
import { useState, type MouseEvent } from 'react'
import { cn } from '@/lib/cn'
import { ago } from '@/lib/time'
import { displayState, type SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { StatusIcon } from '@/components/ui/status-icon'

import { RowToggle } from '@/components/ui/row-toggle'
import { ink, look, treeLink } from '@/components/ui/intents'

/** What a side chat is about: its last word, else that it is one (its name is its parent's). */
const aboutOf = ({ session }: SessionEntry) =>
  (session.summary?.detail || session.summary?.recent || session.last_message || '').replace(/\s+/g, ' ').trim() || 'Side chat'

/** The side chats held by a row, folded to one line under it ("2 side chats") that opens to them: each a
 *  short line on a rule, opening that side chat. Open while one of them is the page shown. Sits in the
 *  row's slot, under what it says. */
export function SideChats({
  entries,
  selectedKey,
  tabs = false,
  replace,
}: {
  entries: SessionEntry[]
  selectedKey?: string
  tabs?: boolean
  replace?: boolean
}) {
  const navigate = useNavigate()
  const [open, setOpen] = useState(() => entries.some((e) => e.key === selectedKey))
  const unread = entries.filter((e) => e.session.unread).length // still seen when folded
  const openInNewTab = (entry: SessionEntry) => {
    useSessionTabs.getState().openTab(makeSessionTab(entry.daemon.id, entry.session.id, entry.session.name), { mode: 'new' })
    void navigate({
      to: '/d/$daemonId/s/$sessionId',
      params: { daemonId: entry.daemon.id, sessionId: entry.session.id },
      search: true,
      replace,
    })
  }
  const onClick = (entry: SessionEntry) => (e: MouseEvent<HTMLAnchorElement>) => {
    if (!tabs) return
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.button === 0) {
      e.preventDefault()
      openInNewTab(entry)
    }
  }
  const onMouseDown = (e: MouseEvent<HTMLAnchorElement>) => {
    if (tabs && e.button === 1) e.preventDefault()
  }
  const onAuxClick = (entry: SessionEntry) => (e: MouseEvent<HTMLAnchorElement>) => {
    if (!tabs || e.button !== 1) return
    e.preventDefault()
    openInNewTab(entry)
  }
  return (
    <div>
      <RowToggle
        icon={<MessageSquareText />}
        label={`${entries.length} side chat${entries.length === 1 ? '' : 's'}`}
        unread={unread}
        open={open}
        onToggle={() => setOpen(!open)}
      />
      {open ? (
        <ul aria-label="Side chats" className={`${look.rule.left} flex flex-col`}>
          {entries.map((entry) => (
            <li key={entry.key}>
              <Link
                to="/d/$daemonId/s/$sessionId"
                params={{ daemonId: entry.daemon.id, sessionId: entry.session.id }}
                search={true}
                replace={replace}
                aria-current={entry.key === selectedKey ? 'page' : undefined}
                onClick={onClick(entry)}
                onMouseDown={onMouseDown}
                onAuxClick={onAuxClick(entry)}
                className={cn(treeLink({ selected: entry.key === selectedKey }), ink.body, 'flex items-center gap-2 py-1.5 pr-2 pl-3')}
              >
                <StatusIcon state={displayState(entry.session)} unread={entry.session.unread} className="size-3.5 shrink-0" />
                <span className={cn('min-w-0 flex-1 truncate', entry.session.unread ? ink.strong : ink.quiet)}>{aboutOf(entry)}</span>
                <time className={`${ink.count} ${ink.meta} shrink-0`} dateTime={entry.session.updated_at}>
                  {ago(entry.session.updated_at)}
                </time>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}
