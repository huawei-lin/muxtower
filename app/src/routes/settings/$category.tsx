import { createFileRoute } from '@tanstack/react-router'
import { CategoryPage } from '@/features/settings/components/category-page'

/** `focus`: a row or group a search lands on; `on`: the machine the per-machine rows are of (a node of `hub`, else
 *  of the first hub); `hub`: another hub than the first. */
type Search = { focus?: string; on?: string; hub?: string }

const text = (value: unknown) => (typeof value === 'string' && value ? value : undefined)

export const Route = createFileRoute('/settings/$category')({
  validateSearch: (search: Record<string, unknown>): Search =>
    Object.fromEntries((['focus', 'on', 'hub'] as const).flatMap((k) => (text(search[k]) ? [[k, text(search[k])]] : []))) as Search,
  component: Category,
})

function Category() {
  const { category } = Route.useParams()
  const { focus, on, hub } = Route.useSearch()
  return <CategoryPage category={category} focus={focus} on={on} hub={hub} />
}
