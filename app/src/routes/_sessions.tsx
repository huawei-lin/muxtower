import { Link, Outlet, createFileRoute, useMatch } from '@tanstack/react-router'
import { Archive, BellOff, CheckCheck, EyeOff, Plus, RotateCcw, SearchX, Server } from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { HeaderButton } from '@/components/ui/header-link'
import { Drawer, DrawerContent } from '@/components/ui/drawer'
import { DropdownMenuSeparator } from '@/components/ui/dropdown-menu'
import { EmptyState } from '@/components/ui/empty-state'
import { Pane, PaneBody, PaneHeader } from '@/components/ui/pane'
import { ResizeHandle } from '@/components/ui/resize-handle'
import { QuickApproval } from '@/features/approval/components/quick-approval'
import { PairCodeForm } from '@/features/pairing/components/pair-code-form'
import { DaemonAlerts } from '@/features/sessions/components/daemon-alerts'
import { FirstVisitPrompt } from '@/features/settings/components/first-visit-prompt'
import { ArchiveTools } from '@/features/sessions/components/archive-tools'
import { InterruptedBanner } from '@/features/sessions/components/interrupted'
import { ExpiredLogins } from '@/features/daemons/components/expired-logins'
import { ListChips } from '@/features/sessions/components/list-chips'
import { ListMenu, ScopeChip, SearchField } from '@/features/sessions/components/list-controls'
import { useSidebarPull } from '@/features/sessions/hooks/use-sidebar-pull'
import { useLayoutDrawer } from '@/lib/layout-drawer'
import { presetForQuery } from '@/features/sessions/model/new-here'
import { SessionList } from '@/features/sessions/components/session-list'
import { SessionTabBar } from '@/features/sessions/components/session-tab-bar'
import { ListSkeleton } from '@/features/sessions/components/list-skeleton'
import { Loading, Skeleton } from '@/components/ui/skeleton'
import { useOpenedHere } from '@/features/sessions/hooks/use-opened-here'
import { useChipSwitch } from '@/features/sessions/hooks/use-chip-switch'
import { useScrollMemory } from '@/features/sessions/hooks/use-scroll-memory'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { useSessionTabsSync } from '@/features/sessions/hooks/use-session-tabs-sync'
import { belongingsOf } from '@/features/sessions/model/belongs'
import { entryKey, folderName, isAssistant } from '@/features/sessions/model/facets'
import { keptEntries, keptGroups } from '@/features/sessions/model/kept'
import { facetsOf } from '@/features/sessions/model/counts'
import { filterEntries, groupEntries, queryTitle } from '@/features/sessions/model/query'
import { foldForks } from '@/features/sessions/model/forks'
import { foldSideChats } from '@/features/sessions/model/side-chats'
import { parseListSearch, toQuery } from '@/features/sessions/model/search'
import { useChipGroupsState } from '@/features/sessions/api/use-chip-groups'
import { useProjectOrder, useSaveProjectOrder } from '@/features/sessions/api/use-project-order'
import { byRole, chipMembers } from '@/features/sessions/model/chip-groups'
import { searchTerms } from '@/features/sessions/model/filter'
import { ProjectChips } from '@/features/sessions/components/project-chips'
import { useListMemory, useListPrefs, useNewSessionRequest } from '@/features/sessions/store'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { useFilePreviewStore } from '@/features/conversation/file-preview-store'
import { cn } from '@/lib/cn'
import { registerSessionTabCleanup } from '@/lib/session-scroll'
import { useUnpairedDaemons } from '@/lib/daemons/store'
import { useNodeNames } from '@/lib/daemons/use-nodes'
import {
  LIST_WIDTH_MAX,
  LIST_WIDTH_MIN,
  MAIN_MIN_WIDTH,
  listDrawerWidthCss,
  listWidthCss,
  useLayoutPrefs,
  useListHeaderCompact,
  usePanes,
} from '@/lib/layout-prefs'
import { useControlSize } from '@/lib/use-control-size'
import { ink, look } from '@/components/ui/intents'
import { HeaderLinkMenuItems, HeaderLinks, PanesSwitchMenuItems, ShowPanes, ShowSidebarOver, useHeaderLinksMark } from './-panes'
import { PlanUsageChip } from '@/features/plan-usage/components/plan-usage-chip'

export const Route = createFileRoute('/_sessions')({ validateSearch: parseListSearch, component: SessionsLayout })

/**
 * The session list next to the open session (from `md`), or on phones the list alone and, while a
 * session is open, the list as a drawer over it (its header's menu button opens it). The list stays
 * mounted while a session is open, and keeps its scroll position per query.
 */
function SessionsLayout() {
  const search = Route.useSearch()
  const { groups: chipGroups, known: chipGroupsKnown } = useChipGroupsState()
  const projectOrder = useProjectOrder()
  const saveOrder = useSaveProjectOrder()
  const group = useListPrefs((s) => s.group)
  // The same object while the search and the chips are (what is given it is drawn again only on a change).
  const query = useMemo(
    () => ({ ...toQuery(search, group), chip: chipMembers(search.chip, chipGroups) ?? undefined }), // the second chip row's
    [search, group, chipGroups],
  )
  const { entries, daemons, loading } = useSessionEntries()
  const unpaired = useUnpairedDaemons()
  // Its params only, kept while equal: the layout draws again when another session opens, not on each step
  // of the router's navigation (the match itself is a new object at each).
  const open = useMatch({
    from: '/_sessions/d/$daemonId/s/$sessionId',
    shouldThrow: false,
    select: (m) => ({ params: m.params }),
  })
  const inboxOpen = Boolean(useMatch({ from: '/_sessions/inbox', shouldThrow: false, select: () => true }))
  const panes = usePanes(Boolean(open))
  const tabsEnabled = useSessionTabs((s) => s.enabled)
  const tabsActive = tabsEnabled && panes.split
  useSessionTabsSync(open?.params, entries, tabsActive)
  useEffect(
    () =>
      registerSessionTabCleanup((key) => {
        if (key === null) useFilePreviewStore.getState().clearAll()
        else useFilePreviewStore.getState().clear(key)
      }),
    [],
  )
  const controlSize = useControlSize()
  const asDrawer = panes.listInDrawer // beside an open session the layout leaves out, as on a phone
  const dockedList = panes.split && !asDrawer
  const splitContainer = useRef<HTMLDivElement>(null)
  const listPane = useRef<HTMLElement>(null)
  const listWidth = useLayoutPrefs((s) => s.listWidth)
  const setListWidth = useLayoutPrefs((s) => s.setListWidth)
  const compactHeader = useListHeaderCompact(listPane, panes)
  const foldedLinksMark = useHeaderLinksMark(!panes.sidebarDocked && compactHeader.foldLinks)
  const sidebarOver = panes.listInDrawer && !panes.split // a phone: the sidebar is a drawer over the list's
  useSidebarPull(listPane, panes.sidebarAlone || sidebarOver, sidebarOver) // a swipe right on the list: the sidebar, one level up
  const listRef = useRef<HTMLDivElement>(null)
  const listKey = JSON.stringify(query)
  const drawerOpen = useLayoutDrawer((s) => s.open)
  const setDrawer = useLayoutDrawer((s) => s.setOpen)
  const setPull = useLayoutDrawer((s) => s.setPull)
  const setSidebarSlot = useLayoutDrawer((s) => s.setSidebarSlot)
  const withSidebar = asDrawer && panes.split // the sidebar beside the list in the drawer, as they dock
  useScrollMemory(listRef, listKey, !asDrawer || drawerOpen, !loading)
  useEffect(() => useListMemory.setState({ lastSearch: search }), [search])

  const visible = useMemo(() => filterEntries(entries, query), [entries, query])
  const facets = useMemo(() => facetsOf(entries), [entries])
  const startNew = useNewSessionRequest((s) => s.start)
  const scopeDaemonId = visible.find((e) => !isAssistant(e.session))?.daemon.id ?? daemons[0]?.daemon.id ?? ''
  const scopeNodes = useNodeNames(scopeDaemonId)
  const scopePreset = useMemo(() => presetForQuery(entries, scopeNodes, query), [entries, scopeNodes, query])
  const selectedKey = open ? entryKey(open.params.daemonId, open.params.sessionId) : undefined
  const chooseChip = useChipSwitch(listRef, {
    search,
    entries,
    groups: chipGroups,
    projectOrder,
    open: open ? { ...open.params, listed: visible.some((e) => e.key === selectedKey) } : undefined,
    beside: panes.split && panes.shown !== 'session', // where a session shows beside the list
  })
  // On a phone the list is a page of its own: back on it, the session just left stays marked (and in view),
  // so one sees where one was.
  const canSplit = panes.split
  const lastOpen = useListMemory((s) => s.lastOpen)
  useEffect(() => {
    if (selectedKey) useListMemory.setState({ lastOpen: selectedKey })
  }, [selectedKey])
  const markedKey = selectedKey ?? (canSplit ? undefined : lastOpen)
  const opened = useOpenedHere(
    listKey,
    selectedKey,
    visible.some((e) => e.key === selectedKey),
  )
  const kept = keptEntries(entries, visible, opened, query)

  if (!daemons.length) return <Onboarding unpairedName={unpaired[0]?.name} unpairedUrl={unpaired[0]?.url} />

  // Side chats sit under the session they were asked beside, folded (one that needs you stays out);
  // forks are listed under the session they were forked from.
  const { shown: unfolded, sideChats } = foldSideChats(visible)
  const { shown, forks } = foldForks(unfolded)
  const places = belongingsOf(entries) // where each belongs among every known session, not only those shown
  const groups = [...groupEntries(shown, query.group, projectOrder, places), ...keptGroups(kept)]
  const count = visible.filter((e) => !isAssistant(e.session)).length
  const { title, within } = queryTitle(query)
  const counted = `${count} session${count === 1 ? '' : 's'}`

  return (
    <div ref={splitContainer} className="flex min-h-0 min-w-0 flex-1">
      <Drawer
        drawer={asDrawer}
        open={drawerOpen}
        onOpenChange={setDrawer}
        onPull={setPull}
        wide={withSidebar}
        label="Sessions"
        resize={
          asDrawer && !withSidebar
            ? {
                value: listWidth,
                min: LIST_WIDTH_MIN,
                max: LIST_WIDTH_MAX,
                widthCss: listDrawerWidthCss,
                maxWidth: () => Math.min(LIST_WIDTH_MAX, Math.floor(window.innerWidth * 0.92)),
                onCommit: setListWidth,
                onReset: () => setListWidth(null),
              }
            : undefined
        }
      >
        {withSidebar ? (
          <div ref={setSidebarSlot} className={`${look.bar.side} flex w-56 shrink-0 flex-col pt-[env(safe-area-inset-top)]`} />
        ) : null}
        {/* Beside a session: the list's own widths. In its drawer: the rest of the drawer's width (a 20rem list
            left an empty strip in it between md and xl, as on a car's screen). */}
        <Pane
          ref={listPane}
          ruled
          className={asDrawer ? 'flex min-w-0 flex-1 pt-[env(safe-area-inset-top)]' : 'relative flex w-full md:w-80 md:shrink-0 xl:w-96'}
          style={dockedList && listWidth !== null ? { width: listWidthCss(listWidth) } : undefined}
          aria-label="Sessions"
          data-component="session list"
        >
          {/* In a shut drawer (a phone, a session open): drawn after what shows, shown once the drawer is wanted. */}
          <DrawerContent>
            <PaneHeader
              // One panel-left, never the layout switch (the sidebar it opens has that at its top-left): the row's
              // icon buttons are all one `HeaderButton` of the pointer's size, one gap apart.
              leading={panes.sidebarAlone ? <ShowPanes list={false} daemons={false} /> : sidebarOver ? <ShowSidebarOver /> : null}
              title={
                <h1 className="truncate" title={title}>
                  {query.folder ? folderName(title) : title}
                </h1>
              }
              subtitle={loading ? <Skeleton className="w-20" /> : within ? `${within} · ${counted}` : counted}
              actions={
                <>
                  {/* Where the sidebar is not docked, its Inbox and Settings one tap away when room allows;
                      when the pane is narrowed, they fold into the list menu with an aggregated mark. */}
                  {panes.sidebarDocked || compactHeader.foldLinks ? null : <HeaderLinks />}
                  <ListMenu
                    query={query}
                    unread={visible.filter((e) => e.session.unread)}
                    agents={facets.agents.length > 0}
                    accounts={facets.accounts.length > 0}
                    size={controlSize}
                    mark={foldedLinksMark}
                    extra={
                      !panes.sidebarDocked && (compactHeader.foldLinks || compactHeader.foldLayout) ? (
                        <>
                          {compactHeader.foldLinks ? <HeaderLinkMenuItems /> : null}
                          {compactHeader.foldLinks && compactHeader.foldLayout ? <DropdownMenuSeparator /> : null}
                          {compactHeader.foldLayout ? <PanesSwitchMenuItems /> : null}
                        </>
                      ) : undefined
                    }
                  />
                  {/* The one place to start a session, on every layout (the sidebar is often hidden). */}
                  <HeaderButton
                    icon={<Plus />}
                    label={scopePreset?.label ?? 'New session'}
                    title={scopePreset?.label ?? 'New session'}
                    size={controlSize}
                    onClick={() => startNew(scopePreset?.preset ?? { daemonId: '', node: null, cwd: '' })}
                  />
                </>
              }
            >
              {/* Where the page's one plan-usage chip is the list's (`panes.readingIn`: the sidebar not docked, the list
                  shown), beside the search: the title row has no room to spare for it at every width. */}
              {panes.readingIn !== 'list' ? (
                <SearchField search={search} />
              ) : (
                <div className="flex items-center gap-2">
                  <div className="min-w-0 flex-1">
                    <SearchField search={search} />
                  </div>
                  <PlanUsageChip density="compact" />
                </div>
              )}
              <ListChips query={query} search={search} facets={facets} className="lg:hidden" />
              <ProjectChips
                query={query}
                search={search}
                entries={entries}
                groups={chipGroups}
                loading={!chipGroupsKnown}
                onChoose={chooseChip}
              />
              <ScopeChip query={query} search={search} />
            </PaneHeader>
            <PaneBody ref={listRef}>
              <DaemonAlerts daemons={daemons} />
              {/* Not in the demo: its visitors are asked for no permission, offered no setting. */}
              {import.meta.env.MODE === 'demo' ? null : <FirstVisitPrompt />}
              <InterruptedBanner entries={entries} />
              {query.view === 'archived' ? <ArchiveTools entries={visible} /> : null}
              <ExpiredLogins />
              {groups.length ? (
                <SessionList
                  groups={groups}
                  held={{ sideChats, forks }}
                  ordering={
                    query.group === 'project' ? { stored: projectOrder, save: (projects) => saveOrder.mutate(projects) } : undefined
                  }
                  selectedKey={markedKey}
                  foldScope={query.view === 'archived' ? `archived:${query.group}` : query.group}
                  foldedFirst={query.view === 'archived'}
                  unfolded={Boolean(query.q?.trim())}
                  context={{
                    hideDevice: Boolean(query.device),
                    hideFolder: Boolean(query.folder),
                    hideSource: Boolean(query.source),
                    showAccount: facets.accounts.length > 0 && !query.account,
                    projectTag: byRole(query.chip) || searchTerms(query.q ?? '').roles.length > 0,
                    places,
                    replace: asDrawer, // picked in the drawer: in place of the page it opened on (Back closed it)
                    tabs: tabsActive,
                  }}
                  extra={({ daemon, session }) =>
                    session.needs_attention && session.pending ? (
                      <QuickApproval daemonId={daemon.id} sessionId={session.id} pending={session.pending} />
                    ) : null
                  }
                />
              ) : loading ? (
                <Loading label="Loading sessions…">
                  <ListSkeleton />
                </Loading>
              ) : (
                <div className="p-4">
                  {query.q ? (
                    <EmptyState icon={<SearchX />} title={`No sessions match “${query.q}”`} />
                  ) : query.view === 'needs' ? (
                    <EmptyState icon={<BellOff />} title="Nothing needs you right now" />
                  ) : query.view === 'unread' ? (
                    <EmptyState icon={<CheckCheck />} title="All caught up" />
                  ) : query.view === 'hidden' ? (
                    <EmptyState icon={<EyeOff />} title="Nothing hidden">
                      Swipe a session right, or use its menu, to hide it.
                    </EmptyState>
                  ) : query.view === 'interrupted' ? (
                    <EmptyState icon={<RotateCcw />} title="Nothing interrupted">
                      Sessions a restart cut short wait here to be started again.
                    </EmptyState>
                  ) : query.view === 'archived' ? (
                    <EmptyState icon={<Archive />} title="Nothing archived">
                      Archiving a session ends it and keeps its conversation here.
                    </EmptyState>
                  ) : (
                    <EmptyState title="No sessions here" />
                  )}
                </div>
              )}
            </PaneBody>
          </DrawerContent>
          {dockedList ? (
            <ResizeHandle
              target={listPane}
              label="Resize session list"
              value={listWidth}
              min={LIST_WIDTH_MIN}
              max={LIST_WIDTH_MAX}
              maxWidth={() =>
                Math.min(
                  LIST_WIDTH_MAX,
                  Math.floor((splitContainer.current?.getBoundingClientRect().width ?? window.innerWidth) - MAIN_MIN_WIDTH),
                )
              }
              onCommit={setListWidth}
              onReset={() => setListWidth(null)}
            />
          ) : null}
        </Pane>
      </Drawer>
      <div className={cn('min-h-0 min-w-0 flex-1 flex-col', open ? 'flex' : 'hidden md:flex')}>
        {tabsActive && !inboxOpen ? <SessionTabBar entries={entries} activeKey={selectedKey} loading={loading} /> : null}
        <div className="flex min-h-0 min-w-0 flex-1">
          <Outlet />
        </div>
      </div>
    </div>
  )
}

function Onboarding({ unpairedName, unpairedUrl }: { unpairedName?: string; unpairedUrl?: string }) {
  return (
    <div className="flex flex-1 items-start justify-center overflow-y-auto p-4 md:items-center">
      <div className="w-full max-w-md">
        {unpairedName && unpairedUrl ? (
          <EmptyState icon={<Server />} title={`Pair this device with ${unpairedName}`}>
            <div className="flex flex-col items-center gap-3">
              <p>
                Run <code className={ink.code}>muxtower pair</code> on that machine and enter the code.
              </p>
              <PairCodeForm url={unpairedUrl} />
            </div>
          </EmptyState>
        ) : (
          <EmptyState icon={<Server />} title="No daemons yet">
            Run <code className={ink.code}>muxtower pair</code> on the machine where your agents run, then{' '}
            <Link to="/settings/$category" params={{ category: 'device' }} className={ink.link}>
              add it here
            </Link>
            .
          </EmptyState>
        )}
      </div>
    </div>
  )
}
