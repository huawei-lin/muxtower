import { useMachineSettings } from '@/features/settings/api/use-settings'
import { useOwnDaemons } from '@/lib/daemons/store'

/** The hub setting Read aloud's summaries come from; off is its `switch_off`. */
export const SUMMARIES_SETTING = 'summaries.provider'

/** Whether the hub (`daemonId`, else this device's first) has summaries off, so Read aloud has nothing to say:
 *  false until its settings are read, and on a hub too old to say. */
export function useSummariesOff(daemonId?: string): boolean {
  const first = useOwnDaemons().at(0)?.id ?? ''
  const view = useMachineSettings(daemonId || first).data?.settings.find((s) => s.key === SUMMARIES_SETTING)
  return view?.switch_off != null && view.value === view.switch_off
}
