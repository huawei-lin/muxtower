import { ink } from '@/components/ui/intents'
import { panel } from '../panels/registry'
import { useSettingsPage } from '../model/use-settings-page'

/** A settings sub-page: a panel of its own (the dictionary, the playbook, triggers, voice commands…). */
export function SubPage({ page, project }: { page: string; project?: string }) {
  const { hubs, hub, listed } = useSettingsPage()
  const found = panel(page)
  if (!found?.page) return <p className={ink.hint}>No such page.</p>
  const { Component } = found
  return <Component hubs={hubs} hub={hub} settings={listed.data} project={project} />
}
