import { Link, Outlet, createRootRoute, useMatch } from '@tanstack/react-router'
import { Inbox } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { navItemClass } from '@/components/ui/nav'
import { QuickAddHost } from '@/features/inbox/components/quick-add'
import type { InboxProject } from '@/features/inbox/model/item'
import { useQuickAdd } from '@/features/inbox/store'
import { useInboxDirectory } from './-inbox-directory'
import { AppUpdateBanner } from '@/features/daemons/components/app-update-banner'
import { WebUsageMark } from '@/features/daemons/components/web-usage-mark'
import { NewSessionHost } from '@/features/sessions/components/new-session-host'
import { PaletteHost } from '@/features/palette/components/palette-host'
import { SessionsNav } from '@/features/sessions/components/sessions-nav'
import { useKeepPushSubscriptions } from '@/features/push/hooks/use-keep-push-subscriptions'
import { settledIn, useCloseSettledNotifications, useNotificationClicks } from '@/features/push/hooks/use-notifications'
import { useReportPushLog } from '@/features/push/hooks/use-report-push-log'
import { useForgetRemovedScreens } from '@/features/terminal/screen-store'
import { useAllSessions, useSessionsReceived } from '@/features/sessions/api/use-sessions'
import { isSettled } from '@/features/sessions/model/facets'
import { useDaemonStreams, useRecheckRejected } from '@/lib/api/streams'
import { DaemonsEntry } from '@/features/daemons/components/daemons-entry'
import { useHubFallback } from '@/lib/daemons/use-hub-fallback'
import { useConfiguredDaemons } from '@/lib/runtime-config'
import { useColorScheme } from '@/lib/use-color-scheme'
import { Drawer, DrawerContent } from '@/components/ui/drawer'
import { useDrawerHistory, useLayoutDrawer } from '@/lib/layout-drawer'
import { useLayoutShortcut, usePanes } from '@/lib/layout-prefs'
import { PanesSwitch } from './-panes'
import { ink, look } from '@/components/ui/intents'
import { PlanUsageChip } from '@/features/plan-usage/components/plan-usage-chip'
import { PlanUsageIsland } from '@/features/plan-usage/components/plan-usage-island'

export const Route = createRootRoute({ component: RootLayout })

/** What the sidebar holds, docked or in the drawer: the layout switch (from `md`), views, devices with
 *  their folders, agents, sources; the daemons. In the drawer, a scope chosen replaces the page the drawer
 *  opened on (`useDrawerHistory`), and closes it. */
function Sidebar({ inDrawer = false }: { inDrawer?: boolean }) {
  return (
    <>
      <div className="flex h-14 shrink-0 items-center gap-2 px-4">
        <PanesSwitch />
        {/* In a drawer the switch is enough: no wordmark cut to "muxto…" beside it. */}
        {inDrawer ? null : (
          <Link to="/" className={`${ink.brand} truncate`}>
            muxtower
          </Link>
        )}
        <WebUsageMark />
      </div>
      {/* Docked, the sidebar's head holds the plan-usage chip, a line per account; otherwise the list's header has it. */}
      {inDrawer ? null : (
        <div className="flex shrink-0 px-2 pb-2 empty:hidden">
          <PlanUsageChip density="full" />
        </div>
      )}
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-2 pb-4">
        <InboxEntry replace={inDrawer} />
        <SessionsNav replace={inDrawer} />
      </div>
      <div className={`${look.rule.top} shrink-0 p-2`}>
        <DaemonsEntry replace={inDrawer} />
      </div>
    </>
  )
}

/** The Inbox, first in the sidebar on a line of its own: it is no scope of the session list (every entry under
 *  it is). No count: it is the owner's notes and to-dos, not a queue (a due reminder comes as a push, and
 *  shows as due inside it). */
function InboxEntry({ replace }: { replace: boolean }) {
  return (
    <Link to="/inbox" replace={replace} className={navItemClass}>
      <Inbox aria-hidden />
      <span className="truncate">Inbox</span>
    </Link>
  )
}

/** Closes this device's notifications of sessions now settled, as each list of them comes: on its own, so
 *  only it draws again for a list that came equal. */
function SettledNotifications() {
  const daemons = useAllSessions()
  const received = useSessionsReceived()
  useCloseSettledNotifications((daemonId, sessionId, since) => {
    const known = daemons.find((d) => d.daemon.id === daemonId)
    return settledIn(known && { updatedAt: received[daemonId] ?? 0, sessions: known.sessions }, sessionId, since, isSettled)
  }, Object.values(received).join())
  return null
}

/** The quick-add box (Alt+N), with the projects an item can be for: worked out (from every session) only
 *  while it is open, not again with every change to any session while it is shut. */
function QuickAdd() {
  return useQuickAdd((s) => s.open) ? <QuickAddWithProjects /> : <QuickAddHost projects={NO_PROJECTS} />
}

function QuickAddWithProjects() {
  return <QuickAddHost projects={useInboxDirectory().projects} />
}

const NO_PROJECTS: InboxProject[] = []

/**
 * The app shell: a sidebar (the layout switch; sessions by view, device and folder; daemons), docked where
 * the layout and the screen have it, else in the one drawer (alone, pushing the page aside; or beside the
 * list in the list's drawer, `_sessions`); no tab bar (Daemons is seldom needed: the sidebar, ⌘K and
 * Settings reach it, and a dot says when it wants a look: on the list header's Daemons link where the sidebar
 * is not docked, else on the panel-left).
 */
function RootLayout() {
  useColorScheme()
  useConfiguredDaemons()
  useDaemonStreams()
  useHubFallback()
  useRecheckRejected()
  useKeepPushSubscriptions()
  useNotificationClicks()
  useReportPushLog()
  useForgetRemovedScreens()
  // A boolean: the shell draws again only when a session opens or closes, not on each switch between two.
  const sessionOpen = Boolean(useMatch({ from: '/_sessions/d/$daemonId/s/$sessionId', shouldThrow: false, select: () => true }))
  const panes = usePanes(sessionOpen)
  useLayoutShortcut(panes.split)
  const open = useLayoutDrawer((s) => s.open)
  const setOpen = useLayoutDrawer((s) => s.setOpen)
  const setPull = useLayoutDrawer((s) => s.setPull)
  const slot = useLayoutDrawer((s) => s.sidebarSlot)
  const sidebarOpen = useLayoutDrawer((s) => s.sidebarOpen)
  const setSidebarOpen = useLayoutDrawer((s) => s.setSidebarOpen)
  const setSidebarPull = useLayoutDrawer((s) => s.setSidebarPull)
  // A phone with a session open: the list's drawer has no room for the sidebar beside it, so the sidebar is
  // a drawer over it, one level further left, pushing the list's drawer (and the session under it) aside.
  const sidebarOver = panes.listInDrawer && !panes.split
  // The drawer is the list's (in `_sessions`, the sidebar beside the list from `md`) or the sidebar's alone.
  useDrawerHistory(panes.listInDrawer || panes.sidebarAlone)
  const content = useRef<HTMLDivElement>(null)
  const pushed = open && (panes.sidebarAlone || (sidebarOver && sidebarOpen))
  // Another drawer, or none (docked again: a wider layout, the window widened; a phone back on its list):
  // what was open is gone, and is not open when it next comes back.
  const kind = panes.listInDrawer ? 'list' : panes.sidebarAlone ? 'sidebar' : null
  useEffect(() => {
    if (useLayoutDrawer.getState().open) setOpen(false)
  }, [kind, setOpen])

  return (
    <div className="flex h-dvh overflow-hidden pt-[env(safe-area-inset-top)]">
      <NewSessionHost />
      <PaletteHost />
      <QuickAdd />
      <SettledNotifications />
      <PlanUsageIsland />
      {panes.sidebarDocked ? (
        <aside className={`${look.bar.side} flex w-56 shrink-0 flex-col xl:w-64`} aria-label="Navigation" data-component="sidebar">
          <Sidebar />
        </aside>
      ) : panes.sidebarAlone ? (
        <Drawer drawer open={open} onOpenChange={setOpen} onPull={setPull} label="Navigation" push={content}>
          <div className={`${look.surface} flex w-full flex-col pt-[env(safe-area-inset-top)]`}>
            <DrawerContent>
              <Sidebar inDrawer />
            </DrawerContent>
          </div>
        </Drawer>
      ) : sidebarOver ? (
        <Drawer drawer open={open && sidebarOpen} onOpenChange={setSidebarOpen} onPull={setSidebarPull} label="Navigation" push={content}>
          <div className={`${look.surface} flex w-full flex-col pt-[env(safe-area-inset-top)]`}>
            <DrawerContent>
              <Sidebar inDrawer />
            </DrawerContent>
          </div>
        </Drawer>
      ) : panes.listInDrawer && panes.split && slot ? (
        // Beside the list, in its drawer.
        createPortal(<Sidebar inDrawer />, slot)
      ) : null}

      {/* Pushed aside by the sidebar drawer, never resized (a terminal keeps its size): out of reach meanwhile. */}
      <div ref={content} className="flex min-w-0 flex-1 flex-col" inert={pushed} aria-hidden={pushed || undefined}>
        <AppUpdateBanner />
        <main className="flex min-h-0 flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
