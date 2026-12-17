import { Navigate, createFileRoute } from '@tanstack/react-router'
import { SettingsHome } from '@/features/settings/components/settings-nav'
import { useSettingsPage } from '@/features/settings/model/use-settings-page'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'

export const Route = createFileRoute('/settings/')({ component: SettingsIndex })

/** On a phone the categories, a row each; from `md`, where they are beside the page, the first one. */
function SettingsIndex() {
  const wide = useMediaQuery(SPLIT_QUERY)
  const { categories } = useSettingsPage()
  const first = categories.at(0)
  if (wide && first) return <Navigate to="/settings/$category" params={{ category: first.id }} replace />
  return <SettingsHome categories={categories} />
}
