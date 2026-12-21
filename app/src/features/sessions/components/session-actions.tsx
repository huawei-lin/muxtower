import { useNavigate } from '@tanstack/react-router'
import {
  Archive,
  Eraser,
  Eye,
  EyeOff,
  FolderInput,
  Gauge,
  GitFork,
  Mail,
  MailOpen,
  OctagonX,
  Pencil,
  Pin,
  PinOff,
  SquarePlus,
  SquareTerminal,
  RotateCcw,
  Trash2,
  Users,
  type LucideIcon,
} from 'lucide-react'
import { useState, type ReactNode } from 'react'
import type { Session } from '@/lib/api/types'
import { useForkSession, useInterruptSession } from '../api/use-session-mutations'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { MENU_KEYS } from '@/lib/shortcuts'
import { useHideSession, useMarkRead, usePinSession } from '../api/use-session-marks'
import { useRecoverSessions } from '../api/use-recovery'
import { presetForSession } from '../model/new-here'
import { useNodeNames } from '@/lib/daemons/use-nodes'
import { useSendInput } from '@/features/terminal/api/use-terminal'
import { SPLIT_QUERY } from '@/lib/use-media-query'
import { entryKey } from '../model/facets'
import { useNewSessionRequest } from '../store'
import { useSessionTabs } from '../tabs-store'
import { ContinueDialog } from './continue-dialog'
import { FreshStartDialog } from './fresh-start-dialog'
import { PlaceDialog } from './place-dialog'
import { RenameDialog } from './rename-dialog'
import { ResumeDialog } from './resume-dialog'
import { ArchiveDialog, DeleteDialog, HideInsteadDialog } from './session-dialogs'
import { SessionLaunchError } from './session-launch-error'
import { TeamDialog } from './team-dialog'
import { UsageDialog } from './usage-dialog'

export interface SessionAction {
  id:
    | 'read'
    | 'pin'
    | 'new'
    | 'fork'
    | 'rename'
    | 'place'
    | 'team'
    | 'usage'
    | 'fresh'
    | 'continue'
    | 'hide'
    | 'archive'
    | 'interrupt'
    | 'delete'
    | 'resume'
  label: string
  icon: LucideIcon
  tone?: 'accent' | 'neutral' | 'danger'
  run: () => void
  /** Only in menus: a list row's swipe tray has room for the rest. */
  menuOnly?: boolean
  /** Shown, not offered: why it cannot be done (a menu item, greyed, says so; a swipe tray leaves it out). */
  disabled?: string
}

/** The key that does an action while a menu of them is open (`DropdownMenuItem shortcut`): mnemonic, one
 *  each. */
export const ACTION_KEYS: Partial<Record<SessionAction['id'], string>> = MENU_KEYS // the registry's

/** What the owner can do to a session from anywhere it is shown (a list row's swipe tray or menu, the
 *  session's own menu): mark read or unread, pin or unpin, rename, move (say where it runs), continue in a terminal
 *  (a session only in the Claude app), start fresh (where its runtime can), hide or show, interrupt,
 *  archive (the one way to end it: the agent ends, its history is kept); rename, move and archive only where
 *  its capabilities allow. An archived session can only be deleted from the archive;
 *  one a restart interrupted can be started again or archived. Renders
 *  `children(actions)` plus the dialogs they open (archive and delete ask first). `open`: the session
 *  is the page being shown, so marking it unread, hiding or deleting it goes back to the list first (an
 *  open session is read, and a hidden one has no place beside the list); an archived one stays, read-only. */
export function SessionActions({
  daemonId,
  session,
  open = false,
  children,
}: {
  daemonId: string
  session: Session
  open?: boolean
  children: (actions: SessionAction[]) => ReactNode
}) {
  const navigate = useNavigate()
  const markRead = useMarkRead()
  const hide = useHideSession()
  const pin = usePinSession()
  const recover = useRecoverSessions(daemonId)
  const input = useSendInput(daemonId, session.id)
  const interrupt = useInterruptSession(daemonId, session.id)
  const fork = useForkSession(daemonId, session.id)
  const startHere = useNewSessionRequest((s) => s.start)
  const here = presetForSession(daemonId, session, useNodeNames(daemonId)) // null: not where one can start
  const [dialog, setDialog] = useState<
    'rename' | 'place' | 'team' | 'usage' | 'fresh' | 'continue' | 'archive' | 'delete' | 'resume' | 'fork-error' | null
  >(null)
  const ids = { daemonId, sessionId: session.id }
  const sessionKey = entryKey(daemonId, session.id)
  const leaving = (then: () => void) => {
    if (!open) return then
    return () => {
      const store = useSessionTabs.getState()
      const split = typeof window !== 'undefined' && Boolean(window.matchMedia?.(SPLIT_QUERY).matches)
      if (store.enabled && split && store.tabs.some((t) => t.key === sessionKey)) {
        const { next } = store.closeTab(sessionKey, sessionKey)
        if (next) {
          void navigate({
            to: '/d/$daemonId/s/$sessionId',
            params: { daemonId: next.daemonId, sessionId: next.sessionId },
            search: true,
          }).then(then)
          return
        }
      }
      void navigate({ to: '/', search: true }).then(then)
    }
  }
  const onDeleted = () => {
    const store = useSessionTabs.getState()
    if (!open) store.closeTab(sessionKey)
    leaving(() => {})()
  }

  const remove: SessionAction = { id: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', run: () => setDialog('delete') }
  // Its context and token usage, read-only (its ⓘ and its ring open the same).
  const usage: SessionAction = {
    id: 'usage',
    label: 'Context & usage',
    icon: Gauge,
    tone: 'neutral',
    run: () => setDialog('usage'),
    menuOnly: true,
  }
  const archive: SessionAction = { id: 'archive', label: 'Archive', icon: Archive, tone: 'neutral', run: () => setDialog('archive') }
  // One a restart interrupted (its recovery failed): started again, or archived with its history.
  const actions: SessionAction[] =
    session.interrupted_at || session.sleeping
      ? [{ id: 'resume', label: 'Start again', icon: RotateCcw, tone: 'accent', run: () => recover.mutate([session.id]) }, archive]
      : session.archived_at
        ? [...resumeArchived(), ...forkAction(), ...continued(false), remove]
        : liveActions()

  /** Branches this conversation into a new independent session, leaving the original untouched. */
  function forkAction(): SessionAction[] {
    if (!session.capabilities.fork) return []
    return [
      {
        id: 'fork',
        label: 'Fork',
        icon: GitFork,
        tone: 'neutral',
        menuOnly: true,
        disabled: fork.isPending ? 'Forking…' : undefined,
        run: () =>
          fork.mutate(
            {},
            {
              onSuccess: (created) => {
                void navigate({
                  to: '/d/$daemonId/s/$sessionId',
                  params: { daemonId, sessionId: created.id },
                  search: true,
                })
              },
              onError: () => setDialog('fork-error'),
            },
          ),
      },
    ]
  }

  /** Continue in terminal: a session only in the Claude app or on claude.ai, closed there and resumed in a
   *  terminal on its machine; on an archived one, a continue that closed it but did not start it (Retry). */
  function continued(menuOnly: boolean): SessionAction[] {
    if (!session.capabilities.continue_terminal) return []
    return [
      {
        id: 'continue',
        label: 'Continue in terminal',
        icon: SquareTerminal,
        tone: menuOnly ? 'neutral' : 'accent',
        menuOnly,
        run: () => setDialog('continue'),
        disabled: session.continue_blocked ?? undefined,
      },
    ]
  }

  /** An archived session started again with its conversation; when it cannot be, why (another folder can
   *  be given when its own is gone). */
  function resumeArchived(): SessionAction[] {
    const blocked = session.resume_blocked
    if (!session.capabilities.resume && !blocked) return [] // an older daemon: it cannot tell
    const open = () => setDialog('resume')
    const why = blocked && blocked.code !== 'folder' ? blocked.reason : undefined
    return [{ id: 'resume', label: 'Resume', icon: RotateCcw, tone: 'accent', run: open, disabled: why }]
  }

  function liveActions(): SessionAction[] {
    const live: SessionAction[] = [
      session.unread
        ? { id: 'read', label: 'Read', icon: MailOpen, tone: 'accent', run: () => markRead.mutate({ ...ids, read: true }) }
        : { id: 'read', label: 'Unread', icon: Mail, tone: 'accent', run: leaving(() => markRead.mutate({ ...ids, read: false })) },
      session.pinned
        ? { id: 'pin', label: 'Unpin', icon: PinOff, tone: 'neutral', run: () => pin.mutate({ ...ids, pinned: false }) }
        : { id: 'pin', label: 'Pin', icon: Pin, tone: 'neutral', run: () => pin.mutate({ ...ids, pinned: true }) },
    ]
    // Another session where this one is: its machine and folder (and its team), only typing left.
    if (here)
      live.push({
        id: 'new',
        label: 'New here',
        icon: SquarePlus,
        tone: 'neutral',
        menuOnly: true,
        run: () => here && startHere(here),
      })
    live.push(...forkAction())
    if (session.capabilities.rename)
      live.push({ id: 'rename', label: 'Rename', icon: Pencil, tone: 'neutral', run: () => setDialog('rename'), menuOnly: true })
    if (session.capabilities.place)
      live.push({ id: 'place', label: 'Move', icon: FolderInput, tone: 'neutral', run: () => setDialog('place'), menuOnly: true })
    live.push({ id: 'team', label: 'Team', icon: Users, tone: 'neutral', run: () => setDialog('team'), menuOnly: true })
    live.push(usage)
    // Its conversation cleared and its role told again (asks first, with the words): where its runtime can.
    if (session.capabilities.fresh_start)
      live.push({
        id: 'fresh',
        label: 'Fresh start',
        icon: Eraser,
        tone: 'neutral',
        menuOnly: true,
        run: () => setDialog('fresh'),
        disabled: session.fresh_start ? 'Starting fresh now' : undefined,
      })
    live.push(...continued(true))
    live.push(
      session.hidden
        ? { id: 'hide', label: 'Show', icon: Eye, tone: 'neutral', run: () => hide.mutate({ ...ids, hidden: false }) }
        : { id: 'hide', label: 'Hide', icon: EyeOff, tone: 'neutral', run: leaving(() => hide.mutate({ ...ids, hidden: true })) },
    )
    if (session.capabilities.archive) live.push(archive)
    // What it is doing now, stopped (its source's way, else its runtime's keys); the session goes on. A daemon
    // too old to say (`capabilities.interrupt` missing) is sent Escape for a terminal's, as before.
    const stops = interruptOf(session)
    if (session.state === 'busy' && stops)
      live.push({
        id: 'interrupt',
        label: 'Interrupt',
        icon: OctagonX,
        tone: 'neutral',
        menuOnly: true,
        run: () => (stops === 'route' ? interrupt.mutate() : input.mutate({ key: 'Escape' })),
      })
    return live
  }

  return (
    <>
      {children(actions)}
      {dialog === 'resume' ? <ResumeDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} /> : null}
      {dialog === 'rename' ? <RenameDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} /> : null}
      {dialog === 'place' ? <PlaceDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} /> : null}
      {dialog === 'usage' ? <UsageDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} /> : null}
      {dialog === 'fresh' ? <FreshStartDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} /> : null}
      {dialog === 'team' ? <TeamDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} /> : null}
      {dialog === 'continue' ? <ContinueDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} /> : null}
      {dialog === 'archive' && session.capabilities.archive_ends === false ? (
        <HideInsteadDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} onDone={leaving(() => {})} />
      ) : dialog === 'archive' ? (
        <ArchiveDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} />
      ) : null}
      {dialog === 'delete' ? (
        <DeleteDialog daemonId={daemonId} session={session} onClose={() => setDialog(null)} onDone={onDeleted} />
      ) : null}
      {dialog === 'fork-error' && fork.error ? (
        <Dialog open onOpenChange={(isOpen) => !isOpen && setDialog(null)}>
          <DialogContent title={`Could not fork ${session.name}`}>
            <div className="flex flex-col gap-3">
              <SessionLaunchError error={fork.error} daemonId={daemonId} node={session.node} />
              <Button type="button" onClick={() => setDialog(null)}>
                Close
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      ) : null}
    </>
  )
}

/** How its turn is stopped: by the daemon's interrupt route (`capabilities.interrupt`), by Escape for a
 *  terminal's from a daemon too old to say, or not at all. */
export function interruptOf(session: Session): 'route' | 'escape' | null {
  const said = (session.capabilities as { interrupt?: boolean }).interrupt
  if (said !== undefined) return said ? 'route' : null
  return session.capabilities.screen ? 'escape' : null
}
