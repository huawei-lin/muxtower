import { Link, useMatch, useNavigate, useRouter, useSearch } from '@tanstack/react-router'
import { Archive, CircleAlert, CircleCheck, EyeOff, Layers, LoaderCircle, Monitor, RotateCcw, UserRound } from 'lucide-react'
import { createContext, useContext, useState, type MouseEvent, type ReactNode } from 'react'
import { NavCount, NavSection, navItemClass, navItemRoom, navSubItemClass } from '@/components/ui/nav'
import { cn } from '@/lib/cn'
import { shortFolderNames } from '../model/facets'
import type { MachineUsage } from '@/lib/api/types'
import { WarningMark } from '@/components/ui/warning-mark'
import { alertText } from '@/lib/daemons/usage'
import { useMachineUsage } from '@/lib/daemons/use-usage'
import { nestFolders } from '../model/folders'
import { PlaceIcon } from './place-icon'
import { facetsOf, type DeviceFacet } from '../model/counts'
import { soleSession, toggleable, VIEW_LABEL, VIEWS, type View } from '../model/query'
import { isCurrentScope, parseListSearch, scopeSearch, toQuery, type ListSearch, type Scope } from '../model/search'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { entryKey, type SessionEntry } from '../model/facets'
import { useSessionEntries } from '../hooks/use-session-entries'
import { useProjectOrder } from '../api/use-project-order'
import { useProjectColours } from '../api/use-project-colours'
import { ProjectIcon } from '@/components/ui/project-hue'
import { inProjectOrder } from '../model/project-order'
import { useListPrefs } from '../store'
import { AgentMark } from './agent-mark'
import { TeamCard } from './team-card'
import { projectOfRow } from '../model/team'
import { filterEntries } from '../model/query'
import { sourceIcon } from './source-icon'
import { Button } from '@/components/ui/button'
import { Chevron } from '@/components/ui/indicators'
import { ink } from '@/components/ui/intents'

/** Opens the scope's only session with it, when that is what a click on it would show (see `useSoleOpener`). */
const SoleOpener = createContext<(event: MouseEvent, target: ListSearch) => void>(() => {})
/** In the phone's drawer: a scope replaces the page it opened on (`useDrawerHistory`). */
const Replace = createContext(false)

/** Side by side with the list (where opening it loses no one), a click on a scope that holds one session
 *  opens it too; not on a phone, not when it is the session already open, and only on a click, never
 *  because the list changed. */
function useSoleOpener(entries: SessionEntry[]) {
  const navigate = useNavigate()
  const split = useMediaQuery(SPLIT_QUERY)
  const group = useListPrefs((s) => s.group)
  const router = useRouter()
  return (event: MouseEvent, target: ListSearch) => {
    if (!split || event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
    // The open session, read at the click: the sidebar need not draw again each time another one opens.
    const open = router.state.matches.find((m) => m.routeId === '/_sessions/d/$daemonId/s/$sessionId')?.params as
      { daemonId: string; sessionId: string } | undefined
    const openKey = open ? entryKey(open.daemonId, open.sessionId) : undefined
    const sole = soleSession(entries, toQuery(target, group), openKey)
    if (!sole) return
    event.preventDefault()
    void navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId: sole.daemon.id, sessionId: sole.session.id }, search: target })
  }
}

/** A sidebar entry for a scope of the list. It is current by the list's search params, also while one
 *  of its sessions is open (the router alone would only see that on the list's own path). */
function ScopeLink({
  search,
  scope,
  className,
  children,
  title,
  indent,
}: {
  search: ListSearch
  scope: Scope
  className: string
  children: ReactNode
  title?: string
  /** Levels below its parent entry (a folder inside another). */
  indent?: number
}) {
  const openSole = useContext(SoleOpener)
  const replace = useContext(Replace)
  const target = scopeSearch(search, scope)
  // The Inbox is what is open. A boolean (`select`), not the whole match: every link would draw again at each
  // navigation otherwise (0.1.218's switch speed).
  const elsewhere = useMatch({ from: '/_sessions/inbox', shouldThrow: false, select: () => true }) === true
  return (
    <Link
      to="/"
      replace={replace}
      search={target}
      onClick={(event) => openSole(event, target)}
      activeOptions={{ exact: true }}
      data-current={!elsewhere && isCurrentScope(search, scope)}
      className={className}
      title={title}
      style={indent ? { paddingLeft: `calc(2.25rem + ${indent}rem)` } : undefined}
    >
      {children}
    </Link>
  )
}

const VIEW_ICONS: Record<View, typeof Layers> = {
  all: Layers,
  needs: CircleAlert,
  unread: CircleCheck,
  working: LoaderCircle,
  hidden: EyeOff,
  archived: Archive,
  interrupted: RotateCcw,
}
const FOLDERS_SHOWN = 8

/** A device and, unless folded, its folders: a folder inside another listed one indented under it. */
function DeviceTree({
  device,
  search,
  usage,
  entries,
}: {
  device: DeviceFacet
  search: ListSearch
  usage?: MachineUsage
  entries: SessionEntry[]
}) {
  const alerts = usage && !usage.stale ? (usage.alerts ?? []) : []
  const folded = useListPrefs((s) => s.folded.includes(device.label))
  const toggle = useListPrefs((s) => s.toggleFolded)
  const [all, setAll] = useState(false)
  const tree = nestFolders(device.folders)
  const more = toggleable(tree.length, FOLDERS_SHOWN)
  const folders = all || !more ? tree : tree.slice(0, FOLDERS_SHOWN)
  const names = shortFolderNames(tree.filter((f) => !f.depth).map((f) => f.item.label))
  return (
    <div className="flex flex-col gap-0.5">
      <div className="relative">
        <ScopeLink
          search={search}
          scope={{ device: device.label }}
          className={cn(navItemClass, navItemRoom.start, alerts.length && navItemRoom.end)}
        >
          <Monitor aria-hidden />
          <span className="truncate">{device.shown}</span>
          <NavCount count={device.needs || device.count} alert={device.needs > 0} />
        </ScopeLink>
        <WarningMark
          what={device.shown}
          lines={alerts.map(alertText)}
          details={alerts.flatMap((a) => (a.detail ? [a.detail] : []))}
          className="absolute top-1/2 right-1 -translate-y-1/2"
        />
        {device.folders.length ? (
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={folded ? `Show folders of ${device.label}` : `Hide folders of ${device.label}`}
            aria-expanded={!folded}
            onClick={() => toggle(device.label)}
            className="absolute top-1/2 left-1 -translate-y-1/2"
          >
            <Chevron open={!folded} />
          </Button>
        ) : null}
      </div>
      {folded
        ? null
        : folders.map(({ item: f, depth, name, total, needsTotal }) => (
            <TeamCard
              key={f.label}
              project={projectOfRow(filterEntries(entries, { view: 'all', group: 'status', device: device.label, folder: f.label }))}
              entries={entries}
              device={device.label}
            >
              <ScopeLink
                search={search}
                scope={{ device: device.label, folder: f.label }}
                className={navSubItemClass}
                title={f.title ?? f.label}
                indent={depth}
              >
                <PlaceIcon kind={f.kind} />
                <span className="truncate">{depth ? name : names.get(f.label)}</span>
                <NavCount count={needsTotal || total} alert={needsTotal > 0} />
              </ScopeLink>
            </TeamCard>
          ))}
      {!folded && more ? (
        <Button variant="plain" className={cn(navSubItemClass, ink.quiet)} onClick={() => setAll((v) => !v)}>
          {all ? 'Fewer folders' : `${tree.length - FOLDERS_SHOWN} more folders`}
        </Button>
      ) : null}
    </div>
  )
}

/** The sidebar: views, each device with its folders, agents when there is more than one, sources, and
 *  accounts when there is more than one, each with its count. The router
 *  marks the entry whose search params the list shows (data-status=active), also while one of its
 *  sessions is open. */
export function SessionsNav({ replace = false }: { replace?: boolean }) {
  const { entries } = useSessionEntries()
  const projectOrder = useProjectOrder() // the owner's order of projects, the same as the list's groups
  const hues = useProjectColours() // each project's colour, a dot before its name
  const facets = facetsOf(entries)
  const usage = useMachineUsage()
  // Parsed in the selector, so it keeps its identity while equal (structural sharing).
  const search = useSearch({ strict: false, select: (s) => parseListSearch(s as Record<string, unknown>), structuralSharing: true })
  const openSole = useSoleOpener(entries)

  return (
    <Replace.Provider value={replace}>
      <SoleOpener.Provider value={openSole}>
        <nav aria-label="Sessions" className="flex flex-col gap-4">
          <NavSection title="Sessions">
            {VIEWS.filter((view) => view !== 'interrupted' || facets.views.interrupted).map((view) => {
              const Icon = VIEW_ICONS[view]
              return (
                <ScopeLink key={view} search={search} scope={{ view }} className={navItemClass}>
                  <Icon aria-hidden />
                  <span className="truncate">{VIEW_LABEL[view]}</span>
                  <NavCount count={facets.views[view]} alert={view === 'needs'} accent={view === 'unread'} />
                </ScopeLink>
              )
            })}
          </NavSection>
          {facets.projects.length > 1 ? (
            <NavSection title="Projects">
              {inProjectOrder(facets.projects, (p) => p.label, projectOrder).map((p) => (
                <ScopeLink key={p.label} search={search} scope={{ project: p.label }} className={navItemClass}>
                  <ProjectIcon hue={hues[p.label] ?? null} className="size-4" />
                  <span className="truncate">{p.label}</span>
                  <NavCount count={p.needs || p.count} alert={p.needs > 0} />
                </ScopeLink>
              ))}
            </NavSection>
          ) : null}
          <NavSection title="Devices">
            {facets.devices.map((d) => (
              <DeviceTree key={d.label} device={d} search={search} usage={usage.get(d.label.toLowerCase())} entries={entries} />
            ))}
          </NavSection>
          {facets.agents.length ? (
            <NavSection title="Agents">
              {facets.agents.map((a) => (
                <ScopeLink key={a.label} search={search} scope={{ agent: a.label }} className={navItemClass}>
                  <AgentMark decorative agent={a.label} mark={a.mark} className="size-4" />
                  <span className="truncate">{a.label}</span>
                  <NavCount count={a.needs || a.count} alert={a.needs > 0} />
                </ScopeLink>
              ))}
            </NavSection>
          ) : null}
          <NavSection title="Sources">
            {facets.sources.map((s) => {
              const Icon = sourceIcon(s.label)
              return (
                <ScopeLink key={s.label} search={search} scope={{ source: s.label }} className={navItemClass}>
                  <Icon aria-hidden />
                  <span className="truncate">{s.label}</span>
                  <NavCount count={s.needs || s.count} alert={s.needs > 0} />
                </ScopeLink>
              )
            })}
          </NavSection>
          {facets.accounts.length ? (
            <NavSection title="Accounts">
              {facets.accounts.map((a) => (
                <ScopeLink key={a.label} search={search} scope={{ account: a.label }} className={navItemClass}>
                  <UserRound aria-hidden />
                  <span className="truncate">{a.label}</span>
                  <NavCount count={a.needs || a.count} alert={a.needs > 0} />
                </ScopeLink>
              ))}
            </NavSection>
          ) : null}
        </nav>
      </SoleOpener.Provider>
    </Replace.Provider>
  )
}
