import { useMatch, useNavigate } from '@tanstack/react-router'
import { MoreHorizontal, PanelTop } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { SwipeAction, SwipeActions } from '@/components/ui/swipe-actions'
import type { Session } from '@/lib/api/types'
import type { SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { SessionActions, type SessionAction } from './session-actions'
import { SessionActionItems, SessionEndItems } from './session-actions-menu'
import { NotifyItems } from './notify-items'
import { SessionRow, type RowContext } from './session-row'

const AT_NAME = { x: 40, y: 28 } // a menu opened from the keyboard: under the row's name

/** A row of the session list with its actions: swipe right on a touch screen (renaming and moving are
 *  in the session's own menu), or the "⋯" that shows on hover with a mouse (which also sets its
 *  notifications; on a phone, the session's own menu does). A right click, or a long press where the
 *  browser takes it for one (Android), opens the same menu where it was pressed. */
export function SessionListRow({
  entry,
  selected,
  context,
  children,
}: {
  entry: SessionEntry
  selected?: boolean
  context?: RowContext
  children?: ReactNode
}) {
  const { daemon, session } = entry
  const navigate = useNavigate()
  // The session shown on the page (not merely marked, as a phone's list marks the one just left): marking
  // it unread, hiding or deleting it from its row leaves it first, or being on screen would read it again.
  // Selected as a boolean: a row draws again only when it becomes, or stops being, the one open (not on
  // every navigation, which would draw the whole list again on each click).
  const open =
    useMatch({
      from: '/_sessions/d/$daemonId/s/$sessionId',
      shouldThrow: false,
      select: (m) => m.params.daemonId === daemon.id && m.params.sessionId === session.id,
    }) ?? false
  const [pressed, setPressed] = useState<{ x: number; y: number } | null>(null)
  // The menus are made when first wanted, not with every row (two Radix menus a row were most of a long
  // list's cost to draw): the "⋯" once a mouse points at the row or it takes focus, the one at the press on
  // its first right click (or long press, or key), each kept after. So are the actions behind them (each
  // menu, and the swipe tray, has its own `SessionActions`, with the dialogs it opens): a row of a list
  // first drawn holds none (their hooks were most of what a row cost to draw).
  const [pointed, setPointed] = useState(false)
  const [pressedOnce, setPressedOnce] = useState(false)
  const press = (at: { x: number; y: number }) => {
    setPressedOnce(true)
    setPressed(at)
  }
  const openInNewTab = () => {
    useSessionTabs.getState().openTab(makeSessionTab(daemon.id, session.id, session.name), { mode: 'new' })
    void navigate({
      to: '/d/$daemonId/s/$sessionId',
      params: { daemonId: daemon.id, sessionId: session.id },
      search: true,
      replace: context?.replace,
    })
  }
  const onOpenInNewTab = context?.tabs ? openInNewTab : undefined
  return (
    <SwipeActions actions={<RowTray daemonId={daemon.id} session={session} open={open} />}>
      <div
        className="group relative [-webkit-touch-callout:none]"
        onPointerEnter={(e) => e.pointerType === 'mouse' && setPointed(true)}
        onFocus={() => setPointed(true)}
        onContextMenu={(e) => {
          e.preventDefault() // the browser's own menu (open in a new tab…) is not this row's
          const box = e.currentTarget.getBoundingClientRect()
          // From the keyboard (the menu key) it has no place: under the row's name.
          const keyed = e.clientX === 0 && e.clientY === 0
          press(keyed ? AT_NAME : { x: e.clientX - box.left, y: e.clientY - box.top })
        }}
        onKeyDown={(e) => {
          // "." or Shift+F10 on the focused row: its menu, where its keys act (`ACTION_KEYS`).
          if (e.ctrlKey || e.metaKey || e.altKey) return
          if (e.key === '.' || (e.key === 'F10' && e.shiftKey)) {
            e.preventDefault()
            press(AT_NAME)
          }
        }}
      >
        <SessionRow entry={entry} selected={selected} context={context}>
          {children}
        </SessionRow>
        {pointed ? (
          <div className="absolute top-[3.375rem] right-2 hidden opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 has-[[data-state=open]]:opacity-100 pointer-fine:block">
            <SessionActions daemonId={daemon.id} session={session} open={open}>
              {(actions) => (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="secondary" size="icon-xs" aria-label={`Actions for ${session.name}`} title="Actions">
                      <MoreHorizontal />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <Items daemonId={daemon.id} session={session} actions={actions} onOpenInNewTab={onOpenInNewTab} />
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
            </SessionActions>
          </div>
        ) : null}
        {pressedOnce ? (
          <SessionActions daemonId={daemon.id} session={session} open={open}>
            {(actions) => (
              <DropdownMenu open={Boolean(pressed)} onOpenChange={(open) => open || setPressed(null)}>
                <DropdownMenuTrigger asChild>
                  <span
                    aria-hidden
                    tabIndex={-1}
                    className="pointer-events-none absolute size-0"
                    style={{ left: pressed?.x, top: pressed?.y }}
                  />
                </DropdownMenuTrigger>
                {/* Clear of the finger: an item under the press would take the finger's lifting for a choice. */}
                <DropdownMenuContent align="start" sideOffset={12} onCloseAutoFocus={(e) => e.preventDefault()}>
                  <Items daemonId={daemon.id} session={session} actions={actions} onOpenInNewTab={onOpenInNewTab} />
                </DropdownMenuContent>
              </DropdownMenu>
            )}
          </SessionActions>
        ) : null}
      </div>
    </SwipeActions>
  )
}

/** A row's menu: its actions, its notifications, then what ends it. */
function Items({
  daemonId,
  session,
  actions,
  onOpenInNewTab,
}: {
  daemonId: string
  session: Session
  actions: SessionAction[]
  onOpenInNewTab?: () => void
}) {
  return (
    <>
      {onOpenInNewTab ? (
        <>
          <DropdownMenuItem icon={PanelTop} onSelect={onOpenInNewTab}>
            Open in new tab
          </DropdownMenuItem>
          <DropdownMenuSeparator />
        </>
      ) : null}
      <SessionActionItems session={session} actions={actions} />
      <NotifyItems daemonId={daemonId} session={session} />
      <SessionEndItems session={session} actions={actions} />
    </>
  )
}

/** A row's swipe tray: its actions that fit (the rest are in its menus), made once a finger first touches
 *  the row (`SwipeActions`). */
function RowTray({ daemonId, session, open }: { daemonId: string; session: Session; open: boolean }) {
  return (
    <SessionActions daemonId={daemonId} session={session} open={open}>
      {(actions) =>
        actions
          .filter((a) => !a.menuOnly && !a.disabled)
          .map((a) => <SwipeAction key={a.id} icon={a.icon} label={a.label} tone={a.tone} onClick={a.run} />)
      }
    </SessionActions>
  )
}
