import { createFileRoute, redirect } from '@tanstack/react-router'
import { useDaemonsStore } from '@/lib/daemons/store'

/** Where a daemon's settings page went: its machine's page under Settings › Machines (a node's with `node`), or a
 *  project's playbook (`playbook`). Kept for links in older notifications and bookmarks. */
export function daemonSettingsRedirect(daemonId: string, search: { node?: string; playbook?: string }, hubName: string | undefined) {
  if (search.playbook)
    return {
      to: '/settings/$category/$page',
      params: { category: 'teams', page: 'playbook' },
      search: { for: search.playbook, hub: daemonId },
    } as const
  if (search.node || hubName)
    return { to: '/settings/machines/$daemonId/$machine', params: { daemonId, machine: search.node ?? hubName! } } as const
  return { to: '/settings/$category', params: { category: 'machines' } } as const
}

export const Route = createFileRoute('/daemons_/$daemonId/settings')({
  validateSearch: (search: Record<string, unknown>): { node?: string; playbook?: string } => ({
    ...(typeof search.node === 'string' && search.node ? { node: search.node } : {}),
    ...(typeof search.playbook === 'string' && search.playbook ? { playbook: search.playbook } : {}),
  }),
  beforeLoad: ({ params, search }) => {
    const name = useDaemonsStore.getState().daemons.find((d) => d.id === params.daemonId)?.name
    throw redirect({ ...daemonSettingsRedirect(params.daemonId, search, name), replace: true })
  },
})
