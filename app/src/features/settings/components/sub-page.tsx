import { ink } from '@/components/ui/intents'
import { panel } from '../panels/registry'
import { useSettingsPage } from '../model/use-settings-page'

/** A settings sub-page: a panel of its own (the dictionary, the playbook, triggers, voice commands…), of the hub
 *  `hub` names (a hub's machine page links so), else of the first. */
export function SubPage({ page, project, hub: hubId }: { page: string; project?: string; hub?: string }) {
  const { hubs, hub, unknown, listed } = useSettingsPage(hubId)
  const found = panel(page)
  if (!found?.page) return <p className={ink.hint}>No such page.</p>
  if (unknown) return <p className={ink.hint}>Unknown daemon: this device is not paired with it.</p>
  const { Component } = found
  return <Component hubs={hubs} hub={hub} settings={listed.data} project={project} />
}
