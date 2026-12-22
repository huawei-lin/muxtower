import { Outlet, createRootRoute, useMatch } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { QuickAddHost } from '@/features/inbox/components/quick-add'
import type { InboxProject } from '@/features/inbox/model/item'
import { useQuickAdd } from '@/features/inbox/store'
import { useInboxDirectory } from './-inbox-directory'
import { AppUpdateBanner } from '@/features/daemons/components/app-update-banner'
import { NewSessionHost } from '@/features/sessions/components/new-session-host'
import { PaletteHost } from '@/features/palette/components/palette-host'
import { useKeepPushSubscriptions } from '@/features/push/hooks/use-keep-push-subscriptions'
import { settledIn, useCloseSettledNotifications, useNotificationClicks } from '@/features/push/hooks/use-notifications'
import { useReportPushLog } from '@/features/push/hooks/use-report-push-log'
import { useForgetRemovedScreens } from '@/features/terminal/screen-store'
import { useAllSessions, useSessionsReceived } from '@/features/sessions/api/use-sessions'
import { isSettled } from '@/features/sessions/model/facets'
import { openSessionTabForUrl } from '@/features/sessions/tabs-store'
import { useDaemonStreams, useRecheckRejected } from '@/lib/api/streams'
import { useHubFallback } from '@/lib/daemons/use-hub-fallback'
import { useConfiguredDaemons } from '@/lib/runtime-config'
import { forgetEndedAttachments } from '@/lib/attachment-drafts'
import { useAppViewport } from '@/lib/use-app-viewport'
import { useColorScheme } from '@/lib/use-color-scheme'
import { useReadyMark } from '@/lib/use-ready-mark'
import { Drawer, DrawerContent } from '@/components/ui/drawer'
import { useDrawerHistory, useLayoutDrawer } from '@/lib/layout-drawer'
import { ResizeHandle } from '@/components/ui/resize-handle'
import {
  SIDEBAR_WIDTH_MIN,
  SIDEBAR_WIDTH_MAX,
  SIDEBAR_RESERVE,
  paneStyle,
  useLayoutPrefs,
  useLayoutShortcut,
  usePanes,
} from '@/lib/layout-prefs'
import { look } from '@/components/ui/intents'
import { PlanUsageIsland } from '@/features/plan-usage/components/plan-usage-island'
import { useWatchSettingsReturn } from '@/features/settings/model/return-to'

import { Sidebar } from './-sidebar'

export const Route = createRootRoute({ component: RootLayout })

/** Closes this device's notifications of sessions now settled, as each list of them comes: on its own, so
 *  only it draws again for a list that came equal. */
function SettledNotifications() {
  const daemons = useAllSessions()
  const received = useSessionsReceived()
  useEffect(() => {
    for (const { daemon, sessions } of daemons) forgetEndedAttachments(daemon.id, sessions)
  }, [daemons])
  useCloseSettledNotifications((daemonId, sessionId, since) => {
    const known = daemons.find((d) => d.daemon.id === daemonId)
    return settledIn(known && { updatedAt: received[daemonId] ?? 0, sessions: known.sessions }, sessionId, since, isSettled)
  }, Object.values(received).join())
  return null
}

/** Marks the page ready (`useReadyMark`) once the shell is drawn with the first sessions of every daemon paired
 *  at that moment in (with none paired, at once): on its own, so only it draws again as the lists come. */
function ReadyMark() {
  const daemons = useAllSessions()
  useReadyMark(!daemons.some((d) => d.isPending))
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
 * Settings reach it, and a dot says when it wants a look: on the list header's Settings link where the sidebar
 * is not docked, else on the panel-left).
 */
function RootLayout() {
  useColorScheme()
  useAppViewport()
  useConfiguredDaemons()
  useDaemonStreams()
  useHubFallback()
  useRecheckRejected()
  useKeepPushSubscriptions()
  useReportPushLog()
  useForgetRemovedScreens()
  useWatchSettingsReturn()
  // A boolean: the shell draws again only when a session opens or closes, not on each switch between two.
  const sessionOpen = Boolean(useMatch({ from: '/_sessions/d/$daemonId/s/$sessionId', shouldThrow: false, select: () => true }))
  const panes = usePanes(sessionOpen)
  useNotificationClicks((url) => void openSessionTabForUrl(url, panes.split))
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
  const sidebarRef = useRef<HTMLElement>(null)
  const sidebarWidth = useLayoutPrefs((s) => s.sidebarWidth)
  const setSidebarWidth = useLayoutPrefs((s) => s.setSidebarWidth)
  const content = useRef<HTMLDivElement>(null)
  const pushed = open && (panes.sidebarAlone || (sidebarOver && sidebarOpen))
  // Another drawer, or none (docked again: a wider layout, the window widened; a phone back on its list):
  // what was open is gone, and is not open when it next comes back.
  const kind = panes.listInDrawer ? 'list' : panes.sidebarAlone ? 'sidebar' : null
  useEffect(() => {
    if (useLayoutDrawer.getState().open) setOpen(false)
  }, [kind, setOpen])

  return (
    <div className="fixed inset-x-0 top-[var(--app-top,0px)] flex h-[var(--app-height,100dvh)] overflow-hidden pt-[env(safe-area-inset-top)]">
      <NewSessionHost />
      <PaletteHost />
      <QuickAdd />
      <SettledNotifications />
      <ReadyMark />
      <PlanUsageIsland />
      {panes.sidebarDocked ? (
        <aside
          ref={sidebarRef}
          style={paneStyle(sidebarWidth, SIDEBAR_RESERVE)}
          className={`${look.bar.side} relative flex w-56 shrink-0 flex-col xl:w-64`}
          aria-label="Navigation"
          data-component="sidebar"
        >
          <Sidebar />
          <ResizeHandle
            target={sidebarRef}
            label="Resize navigation sidebar"
            min={SIDEBAR_WIDTH_MIN}
            max={SIDEBAR_WIDTH_MAX}
            reserve={SIDEBAR_RESERVE}
            value={sidebarWidth}
            onCommit={setSidebarWidth}
            onReset={() => setSidebarWidth(null)}
          />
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
      <div ref={content} className="flex min-h-0 min-w-0 flex-1 flex-col" inert={pushed} aria-hidden={pushed || undefined}>
        <AppUpdateBanner />
        <main className="flex min-h-0 flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
