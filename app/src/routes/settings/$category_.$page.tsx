import { createFileRoute } from '@tanstack/react-router'
import { SubPage } from '@/features/settings/components/sub-page'

export const Route = createFileRoute('/settings/$category_/$page')({
  // A project's playbook, opened from its Team dialog. `for`, not `project`: that is the session list's filter,
  // which the sidebar reads from any page's address. `hub`: whose (a hub's machine page links so), else the first's.
  validateSearch: (search: Record<string, unknown>): { for?: string; hub?: string } => ({
    ...(typeof search.for === 'string' && search.for ? { for: search.for } : {}),
    ...(typeof search.hub === 'string' && search.hub ? { hub: search.hub } : {}),
  }),
  component: Page,
})

function Page() {
  const { page } = Route.useParams()
  const { for: project, hub } = Route.useSearch()
  return <SubPage page={page} project={project} hub={hub} />
}
