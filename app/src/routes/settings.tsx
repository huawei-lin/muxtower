import { Link, Outlet, createFileRoute, useParams } from '@tanstack/react-router'
import { ArrowLeft, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Pane, PaneBody, PaneHeader } from '@/components/ui/pane'
import { SlidePage } from '@/components/ui/slide-page'
import { SettingsNav } from '@/features/settings/components/settings-nav'
import { useSettingsPage } from '@/features/settings/model/use-settings-page'
import { panel } from '@/features/settings/panels/registry'
import { SETTINGS_SLIDE } from '@/features/settings/model/slide'
import { usePanes } from '@/lib/layout-prefs'
import { useControlSize } from '@/lib/use-control-size'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { ICON_BUTTON_SIZE } from '@/components/ui/button'
import { useDaemon } from '@/lib/daemons/store'
import { useNodes } from '@/lib/daemons/use-nodes'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { ShowPanes } from './-panes'
import { useCloseSettings, useEscapeCloses } from '@/features/settings/model/return-to'

export const Route = createFileRoute('/settings')({ component: SettingsLayout })

/** Where the header's back button goes and what it says: a category back to the list (on a phone), a sub-page or
 *  a machine back to its category. */
function useTrail(): { title: string; subtitle?: string; back?: { to: string; label: string; params?: Record<string, string> } } {
  const { category, page, machine, daemonId } = useParams({ strict: false }) as {
    category?: string
    page?: string
    machine?: string
    daemonId?: string
  }
  // A node's page says which hub it was reached through (by the hub's label, as the hub's own page is titled).
  const hubName = useDaemon(daemonId ?? '')?.name
  // A machine is titled by its label, as everywhere it is shown (its name stays in the URL: its key).
  const me = useDaemonMe(daemonId ?? '').data
  const nodes = useNodes(daemonId ?? '', Boolean(machine)).data
  const isHub = machine === me?.daemon_name
  const label = isHub ? me?.machine_label : nodes?.find((n) => n.name === machine)?.label
  const hub = me?.machine_label ?? me?.daemon_name ?? hubName
  const { categories } = useSettingsPage()
  const titleOf = (id: string) => categories.find((c) => c.id === id)?.title ?? id
  if (machine)
    return {
      title: label ?? machine,
      subtitle: isHub || !hub ? titleOf('machines') : `${titleOf('machines')} · via ${hub}`,
      back: { to: '/settings/$category', params: { category: 'machines' }, label: 'Back to Machines' },
    }
  if (category && page)
    return {
      title: panel(page)?.title ?? page,
      subtitle: titleOf(category),
      back: { to: '/settings/$category', params: { category }, label: `Back to ${titleOf(category)}` },
    }
  if (category) return { title: titleOf(category), subtitle: 'Settings', back: { to: '/settings', label: 'Back to Settings' } }
  return { title: 'Settings' }
}

/** Settings: the categories beside the page from `md` (a list of its own on a phone), the page itself the one part
 *  that slides (`SlidePage`). */
function SettingsLayout() {
  const { sidebarAlone } = usePanes(false)
  const wide = useMediaQuery(SPLIT_QUERY)
  const size = useControlSize()
  const { categories } = useSettingsPage()
  const trail = useTrail()
  // From `md` the categories are always beside the page: only a sub-page or a machine has somewhere to go back to.
  const back = trail.back && (!wide || trail.back.to !== '/settings') ? trail.back : undefined
  // Closing goes back to where Settings was entered from (Back still steps within it): the ✕, or Escape when
  // nothing else takes it (a field, a dialog, a menu).
  const close = useCloseSettings()
  useEscapeCloses(close)
  return (
    <Pane className="flex-1" aria-label="Settings">
      <PaneHeader
        leading={
          back ? (
            <Button asChild variant="outline" size={ICON_BUTTON_SIZE[size]} aria-label={back.label} title={back.label}>
              <Link to={back.to} params={back.params} viewTransition={SETTINGS_SLIDE}>
                <ArrowLeft />
              </Link>
            </Button>
          ) : sidebarAlone ? (
            <ShowPanes list={false} />
          ) : null
        }
        title={<h1>{trail.title}</h1>}
        subtitle={trail.subtitle}
        actions={
          <Button variant="ghost" size={ICON_BUTTON_SIZE[size]} aria-label="Close settings" title="Close settings (Esc)" onClick={close}>
            <X />
          </Button>
        }
      />
      <PaneBody>
        <div className="mx-auto flex w-full max-w-4xl gap-4 p-4">
          {wide ? <SettingsNav categories={categories} /> : null}
          <div className="flex min-w-0 max-w-2xl flex-1 flex-col">
            {/* One per page: a view-transition name is unique in the document. */}
            <SlidePage>
              <Outlet />
            </SlidePage>
          </div>
        </div>
      </PaneBody>
    </Pane>
  )
}
