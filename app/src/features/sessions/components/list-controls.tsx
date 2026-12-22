import { Link, useNavigate } from '@tanstack/react-router'
import { CheckCheck, MonitorCheck, Rows3, Search, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { ControlSize } from '@/components/ui/button'
import { HeaderButton } from '@/components/ui/header-link'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { GROUP_OPTIONS, queryTitle, type GroupBy, type SessionQuery } from '../model/query'
import { useMarkRead } from '../api/use-session-marks'
import type { SessionEntry } from '../model/facets'
import { scopeOf, scopeSearch, type ListSearch } from '../model/search'
import { useListPrefs } from '../store'
import { ink, look } from '@/components/ui/intents'

const SEARCH_DEBOUNCE_MS = 200

/** Filters by name, folder, device or what the session said; kept in the URL (debounced). */
export function SearchField({ search }: { search: ListSearch }) {
  const navigate = useNavigate()
  const [typed, setTyped] = useState(search.q ?? '')
  useEffect(() => setTyped(search.q ?? ''), [search.q])
  useEffect(() => {
    if ((search.q ?? '') === typed) return
    const timer = setTimeout(
      () => void navigate({ to: '.', search: (prev: ListSearch) => ({ ...prev, q: typed || undefined }), replace: true }),
      SEARCH_DEBOUNCE_MS,
    )
    return () => clearTimeout(timer)
  }, [typed, search.q, navigate])
  return (
    <Input
      icon={<Search />}
      type="search"
      value={typed}
      onChange={(e) => setTyped(e.target.value)}
      placeholder="Search sessions"
      aria-label="Search sessions"
      className="h-9"
    />
  )
}

/** The list's view menu: how rows are grouped (remembered as the default), and marking what it shows
 *  read. */
export function ListMenu({
  query,
  unread,
  agents,
  accounts,
  size,
}: {
  query: SessionQuery
  unread: SessionEntry[]
  /** There is more than one agent, or account, to group by. */
  agents: boolean
  accounts: boolean
  /** The header's control size (`useControlSize`), as its other icon buttons. */
  size: ControlSize
}) {
  const navigate = useNavigate()
  const setGroup = useListPrefs((s) => s.setGroup)
  const markRead = useMarkRead()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <HeaderButton icon={<Rows3 />} label="List options" title="Group by, mark read, approve a device" size={size} />
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuLabel>Group by</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={query.group}
          onValueChange={(value) => {
            const group = value as GroupBy
            setGroup(group)
            void navigate({ to: '.', search: (prev: ListSearch) => ({ ...prev, group }) })
          }}
        >
          {GROUP_OPTIONS.filter((o) => !o.only || { agents, accounts }[o.only]).map((o) => (
            <DropdownMenuRadioItem key={o.key} value={o.key} detail={o.detail}>
              {o.label}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          disabled={!unread.length}
          onSelect={() => unread.forEach((e) => markRead.mutate({ daemonId: e.daemon.id, sessionId: e.session.id, read: true }))}
        >
          <CheckCheck /> Mark {unread.length ? `${unread.length} ` : ''}as read
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => void navigate({ to: '/pair/approve' })}>
          <MonitorCheck /> Approve a device
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** What the list is narrowed to (device › folder, an agent, a source, or an account), with a way out;
 *  not a device alone, which the title and the device's own chip say. */
export function ScopeChip({ query, search }: { query: SessionQuery; search: ListSearch }) {
  const scope = scopeOf(query)
  if (!scope || (scope.device && !scope.folder && !scope.agent && !scope.source && !scope.account && !scope.project)) return null
  const folder = scope.folder ? queryTitle(query) : null // named as the list's title says it
  const label = [scope.project, scope.device, folder?.short, scope.agent, scope.source, scope.account].filter(Boolean).join(' › ')
  return (
    <Link
      to="/"
      search={scopeSearch(search, { view: 'all' })}
      className={`${look.pill} ${ink.meta} inline-flex max-w-full items-center gap-1 self-start py-1 pr-2 pl-3`}
      aria-label={`Show everything, not only ${label}`}
      title={folder?.title}
    >
      <span className="truncate">{label}</span>
      <X className={`${ink.quiet} size-3.5 shrink-0`} aria-hidden />
    </Link>
  )
}
