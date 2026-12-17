import { Link, useNavigate } from '@tanstack/react-router'
import { Inbox, Settings } from 'lucide-react'
import { useEffect, useRef, type ComponentProps } from 'react'
import type { ControlSize } from '@/components/ui/button'
import { DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem } from '@/components/ui/dropdown-menu'
import { HeaderLink } from '@/components/ui/header-link'
import { LayoutGlyph, LayoutSwitch, ShowPanesButton } from '@/components/ui/layout-switch'
import { useDaemonsNeedALook } from '@/features/daemons/hooks/use-daemons-need-a-look'
import type { ListMenuMark } from '@/features/sessions/components/list-controls'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { facetsOf } from '@/features/sessions/model/counts'
import { useLayoutDrawer } from '@/lib/layout-drawer'
import { LAYOUT_LABEL, layoutsFor, useLayoutPrefs, usePanes, type Layout } from '@/lib/layout-prefs'
import { useControlSize } from '@/lib/use-control-size'

const PANES: Record<Layout, 1 | 2 | 3> = { full: 3, list: 2, session: 1 }

/** The panel-left at the top-left of the leftmost pane showing, while the layout hides some: opens the
 *  one drawer. "Show sessions" when the list is hidden too (with the sidebar, from `md`), else "Show the
 *  sidebar". It carries how many sessions need the owner, and a dot when a daemon wants a look. Its size is
 *  the pointer's (`useControlSize`), as the header's other icon buttons; in the session header's lead zone always
 *  touch-sized (`size="md"`), and on a phone a back chevron (`variant="back"`): the list is one level up. `daemons: false` where the Settings link beside it has the dot (`HeaderLinks`): one signal, once. */
export function ShowPanes({
  list,
  variant,
  size,
  daemons = true,
}: {
  list: boolean
  variant?: ComponentProps<typeof ShowPanesButton>['variant']
  size?: ControlSize
  daemons?: boolean
}) {
  const { entries } = useSessionEntries()
  const needs = facetsOf(entries).views.needs
  const daemonsLook = useDaemonsNeedALook()
  const look = daemons ? daemonsLook : null
  const open = useLayoutDrawer((s) => s.open)
  const setOpen = useLayoutDrawer((s) => s.setOpen)
  const pointer = useControlSize()
  const base = list ? 'Show sessions' : 'Show the sidebar'
  const label = needs ? `${base} (${needs} need${needs === 1 ? 's' : ''} you)` : look ? `${base} (${look})` : base
  return (
    <ShowPanesButton
      label={label}
      count={needs}
      alert={Boolean(look)}
      expanded={open}
      variant={variant}
      size={size ?? pointer}
      onClick={() => setOpen(true)}
    />
  )
}

/** On a phone, in the list's drawer over a session: the panel-left that opens the sidebar over it, one
 *  level further left (a swipe right on the list does too). Closed again (Back, Esc, a swipe left, a tap
 *  outside), the focus comes back here rather than being lost with the inert list. The list's header has the
 *  Settings link beside it (`HeaderLinks`), so the dot for a daemon is there, not here. */
export function ShowSidebarOver() {
  const open = useLayoutDrawer((s) => s.sidebarOpen)
  const setOpen = useLayoutDrawer((s) => s.setSidebarOpen)
  const size = useControlSize()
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
  return (
    <span ref={here} className="contents">
      <ShowPanesButton label="Show the sidebar" expanded={open} size={size} onClick={() => setOpen(true)} />
    </span>
  )
}

/** The layout switch: the layouts this screen can show, the one shown filled; none on a phone. Only at the
 *  sidebar's top-left, docked or in the drawer: a header the layout leaves panes out of has the panel-left
 *  alone, which opens that drawer, so its icon buttons stay one row of one size. Picked from the drawer, the
 *  drawer closes (what it held may dock now). */
export function PanesSwitch() {
  const { dock, split, shown } = usePanes(false)
  const setLayout = useLayoutPrefs((s) => s.setLayout)
  const close = useLayoutDrawer((s) => s.setOpen)
  if (!shown) return null
  return (
    <LayoutSwitch
      value={shown}
      options={layoutsFor({ dock, split }).map((l) => ({ value: l, label: LAYOUT_LABEL[l], panes: PANES[l] }))}
      onChange={(l) => {
        setLayout(l)
        close(false)
      }}
    />
  )
}

/** The layout switch as radio items inside the list menu when the session list pane is dragged ultra-narrow. */
export function PanesSwitchMenuItems() {
  const { dock, split, shown } = usePanes(false)
  const setLayout = useLayoutPrefs((s) => s.setLayout)
  const close = useLayoutDrawer((s) => s.setOpen)
  if (!shown) return null
  return (
    <>
      <DropdownMenuLabel>Layout</DropdownMenuLabel>
      <DropdownMenuRadioGroup
        value={shown}
        onValueChange={(value) => {
          setLayout(value as Layout)
          close(false)
        }}
      >
        {layoutsFor({ dock, split }).map((l) => (
          <DropdownMenuRadioItem key={l} value={l}>
            <LayoutGlyph panes={PANES[l]} />
            {LAYOUT_LABEL[l]}
          </DropdownMenuRadioItem>
        ))}
      </DropdownMenuRadioGroup>
    </>
  )
}

/** Aggregated corner mark for the list menu when `HeaderLinks` are folded into it: an attention dot for a
 *  daemon wanting a look so alerts are never masked. */
export function useHeaderLinksMark(active: boolean): ListMenuMark | null {
  const look = useDaemonsNeedALook()
  if (!active || !look) return null
  return { alert: true, label: look }
}

/** Inbox and Settings as menu items inside the list menu when the list header is too narrow for 4 trailing icons. */
export function HeaderLinkMenuItems() {
  const navigate = useNavigate()
  const close = useLayoutDrawer((s) => s.setOpen)
  const look = useDaemonsNeedALook()
  const go = (to: '/inbox' | '/settings') => {
    close(false)
    void navigate({ to })
  }
  return (
    <>
      <DropdownMenuItem icon={Inbox} onSelect={() => go('/inbox')}>
        Inbox
      </DropdownMenuItem>
      <DropdownMenuItem icon={Settings} detail={look ?? undefined} tone={look ? 'danger' : undefined} onSelect={() => go('/settings')}>
        Settings
      </DropdownMenuItem>
    </>
  )
}

/** In the list's header while the sidebar is not docked (a phone, a tablet): the Inbox (no count: it is the
 *  owner's notes, not a queue) and Settings, with a dot when a daemon wants a look (as the sidebar's
 *  Settings entry), one tap away instead of two. Docked, the sidebar has both. Touch-sized where the main
 *  pointer is a finger. */
export function HeaderLinks() {
  const look = useDaemonsNeedALook()
  const size = useControlSize()
  return (
    <>
      <HeaderLink link={<Link to="/inbox" />} icon={<Inbox />} label="Inbox" size={size} />
      <HeaderLink
        link={<Link to="/settings" />}
        icon={<Settings />}
        label={look ? `Settings (${look})` : 'Settings'}
        alert={Boolean(look)}
        size={size}
      />
    </>
  )
}
