import { createFileRoute } from '@tanstack/react-router'
import { CategoryPage } from '@/features/settings/components/category-page'

export const Route = createFileRoute('/settings/$category')({ component: Category })

function Category() {
  const { category } = Route.useParams()
  return <CategoryPage category={category} />
}
