import { createFileRoute } from '@tanstack/react-router'
import { SubPage } from '@/features/settings/components/sub-page'

export const Route = createFileRoute('/settings/$category_/$page')({
  // A project's playbook, opened from its Team dialog. `for`, not `project`: that is the session list's filter,
  // which the sidebar reads from any page's address.
  validateSearch: (search: Record<string, unknown>): { for?: string } =>
    typeof search.for === 'string' && search.for ? { for: search.for } : {},
  component: Page,
})

function Page() {
  const { page } = Route.useParams()
  const { for: project } = Route.useSearch()
  return <SubPage page={page} project={project} />
}
