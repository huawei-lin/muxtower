import { createFileRoute, redirect } from '@tanstack/react-router'
import { SubPage } from '@/features/settings/components/sub-page'
import { MOVED_PAGES } from '@/features/settings/model/words'

export const Route = createFileRoute('/settings/$category_/$page')({
  // A project's playbook, opened from its Team dialog. `for`, not `project`: that is the session list's filter,
  // which the sidebar reads from any page's address. `hub`: whose (a hub's machine page links so), else the first's.
  // `incident`: the security history's incident to open (a Todo row's History).
  validateSearch: (search: Record<string, unknown>): { for?: string; hub?: string; incident?: number } => ({
    ...(typeof search.for === 'string' && search.for ? { for: search.for } : {}),
    ...(typeof search.hub === 'string' && search.hub ? { hub: search.hub } : {}),
    ...(Number.isSafeInteger(Number(search.incident)) && Number(search.incident) > 0 ? { incident: Number(search.incident) } : {}),
  }),
  // A former sub-page (plan usage's accounts), now drawn in its group: landed on there, in the group's own category
  // (its id's first part), whatever category the address named.
  beforeLoad: ({ params }) => {
    const group = MOVED_PAGES[params.page]
    if (group)
      throw redirect({ to: '/settings/$category', params: { category: group.split('.')[0]! }, search: { focus: group }, replace: true })
  },
  component: Page,
})

function Page() {
  const { page } = Route.useParams()
  const { for: project, hub } = Route.useSearch()
  return <SubPage page={page} project={project} hub={hub} />
}
