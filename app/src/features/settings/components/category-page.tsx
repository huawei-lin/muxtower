import { Banner } from '@/components/ui/banner'
import { ink } from '@/components/ui/intents'
import { Loading } from '@/components/ui/skeleton'
import { useSettingsPage } from '../model/use-settings-page'
import { GroupView } from './group-view'
import { RestartBanner } from './restart-banner'

/** A settings category: what waits for a restart, then its groups in page order. */
export function CategoryPage({ category: id }: { category: string }) {
  const { hubs, hub, listed, change, changeError, categories } = useSettingsPage()
  if (hub && listed.isPending) return <Loading />
  const category = categories.find((c) => c.id === id)
  if (!category) return <p className={ink.hint}>Nothing to set here.</p>
  return (
    <div className="flex flex-col gap-4">
      <RestartBanner settings={listed.data} />
      {listed.error ? <Banner tone="error">{listed.error.message}</Banner> : null}
      {changeError ? <Banner tone="error">{changeError.message}</Banner> : null}
      {category.groups.map((g) => (
        <GroupView key={g.id} group={g} category={category.id} change={change} panelProps={{ hubs, hub, settings: listed.data }} />
      ))}
    </div>
  )
}
