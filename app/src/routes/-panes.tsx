import { useEffect, useRef, type ComponentProps } from 'react'
import type { ControlSize } from '@/components/ui/button'
import { LayoutSwitch, ShowPanesButton } from '@/components/ui/layout-switch'
import { useDaemonsNeedALook } from '@/features/daemons/hooks/use-daemons-need-a-look'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { facetsOf } from '@/features/sessions/model/counts'
import { useLayoutDrawer } from '@/lib/layout-drawer'
import { LAYOUT_LABEL, layoutsFor, useLayoutPrefs, usePanes, type Layout } from '@/lib/layout-prefs'

const PANES: Record<Layout, 1 | 2 | 3> = { full: 3, list: 2, session: 1 }

/** The panel-left at the top-left of the leftmost pane showing, while the layout hides some: opens the
 *  one drawer. "Show sessions" when the list is hidden too (with the sidebar, from `md`), else "Show the
 *  sidebar". It carries how many sessions need the owner, and a dot when a daemon wants a look. In the
 *  session header's lead zone it is touch-sized (`size="md"`), and on a phone a back chevron (`variant="back"`): the list
 *  is one level up. */
export function ShowPanes({
  list,
  variant,
  size,
}: {
  list: boolean
  variant?: ComponentProps<typeof ShowPanesButton>['variant']
  size?: ControlSize
}) {
  const { entries } = useSessionEntries()
  const needs = facetsOf(entries).views.needs
  const look = useDaemonsNeedALook()
  const open = useLayoutDrawer((s) => s.open)
  const setOpen = useLayoutDrawer((s) => s.setOpen)
  const base = list ? 'Show sessions' : 'Show the sidebar'
  const label = needs ? `${base} (${needs} need${needs === 1 ? 's' : ''} you)` : look ? `${base} (${look})` : base
  return (
    <ShowPanesButton
      label={label}
      count={needs}
      alert={Boolean(look)}
      expanded={open}
      variant={variant}
      size={size}
      onClick={() => setOpen(true)}
    />
  )
}

/** On a phone, in the list's drawer over a session: the panel-left that opens the sidebar over it, one
 *  level further left (a swipe right on the list does too). Closed again (Back, Esc, a swipe left, a tap
 *  outside), the focus comes back here rather than being lost with the inert list. */
export function ShowSidebarOver() {
  const look = useDaemonsNeedALook()
  const open = useLayoutDrawer((s) => s.sidebarOpen)
  const setOpen = useLayoutDrawer((s) => s.setSidebarOpen)
  const wasOpen = useRef(open)
  const here = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (wasOpen.current && !open) {
      const active = document.activeElement
      if (!active || active === document.body || active.closest('[inert]'))
        here.current?.querySelector('button')?.focus({ preventScroll: true })
    }
    wasOpen.current = open
  }, [open])
  const label = look ? `Show the sidebar (${look})` : 'Show the sidebar'
  return (
    <span ref={here} className="contents">
      <ShowPanesButton label={label} alert={Boolean(look)} expanded={open} onClick={() => setOpen(true)} />
    </span>
  )
}

/** The layout switch: the layouts this screen can show, the one shown filled; none on a phone. At the
 *  top-left of the leftmost pane showing, in every layout: the sidebar's (full size), else the list's or
 *  the session's header (`compact`, beside the panel-left). Picked from the drawer, the drawer closes
 *  (what it held may dock now). */
export function PanesSwitch({ compact = false }: { compact?: boolean }) {
  const { dock, split, shown } = usePanes(false)
  const setLayout = useLayoutPrefs((s) => s.setLayout)
  const close = useLayoutDrawer((s) => s.setOpen)
  if (!shown) return null
  return (
    <LayoutSwitch
      value={shown}
      compact={compact}
      options={layoutsFor({ dock, split }).map((l) => ({ value: l, label: LAYOUT_LABEL[l], panes: PANES[l] }))}
      onChange={(l) => {
        setLayout(l)
        close(false)
      }}
    />
  )
}

/** The top-left of a pane's header while the layout hides panes to its left: the switch (always in the
 *  same spot, so a hidden pane is never out of reach), then the panel-left that peeks at them. */
export function PanesLead({ list }: { list: boolean }) {
  return (
    <>
      <PanesSwitch compact />
      <ShowPanes list={list} />
    </>
  )
}
