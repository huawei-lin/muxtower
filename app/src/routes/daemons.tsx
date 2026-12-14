import { createFileRoute, redirect } from '@tanstack/react-router'
import { DIAGNOSTICS_ANCHOR } from '@/features/daemons/components/diagnostics'
import { PUSH_LOG_ANCHOR } from '@/features/push/components/push-log'

/** Where `/daemons` (and its anchors) went: Settings. Kept for links in older notifications and bookmarks. */
export function daemonsRedirect(hash: string) {
  if (hash === 'plan-usage')
    return { to: '/settings/$category/$page', params: { category: 'notifications', page: 'plan-accounts' } } as const
  if (hash === DIAGNOSTICS_ANCHOR || hash === PUSH_LOG_ANCHOR)
    return { to: '/settings/$category', params: { category: 'advanced' }, hash } as const
  return { to: '/settings/$category', params: { category: 'machines' } } as const
}

export const Route = createFileRoute('/daemons')({
  beforeLoad: ({ location }) => {
    throw redirect({ ...daemonsRedirect(location.hash), replace: true })
  },
})
