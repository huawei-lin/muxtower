import { Link } from '@tanstack/react-router'
import { Inbox } from 'lucide-react'
import { look, ink } from '@/components/ui/intents'
import { navItemClass } from '@/components/ui/nav'
import { SettingsEntry } from '@/features/daemons/components/settings-entry'
import { WebUsageMark } from '@/features/daemons/components/web-usage-mark'
import { PlanUsageChip } from '@/features/plan-usage/components/plan-usage-chip'
import { SessionsNav } from '@/features/sessions/components/sessions-nav'
import { PanesSwitch } from './-panes'

/** What the sidebar holds, docked or in the drawer: the layout switch (from `md`), views, devices with
 *  their folders, agents, sources; the daemons. In the drawer, a scope chosen replaces the page the drawer
 *  opened on (`useDrawerHistory`), and closes it. */
export function Sidebar({ inDrawer = false }: { inDrawer?: boolean }) {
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
        <SettingsEntry replace={inDrawer} />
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
