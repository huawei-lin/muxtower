import { useMemo } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { useDaemonsStore } from '@/lib/daemons/store'
import { useChangeSettings, useMachineSettings } from '../api/use-settings'
import type { Changer } from '../components/group-view'
import { isHub } from '../panels/machines'
import { PANEL_IDS } from '../panels/registry'
import { DEVICE_SPECS } from './device-rows'
import { pageModel } from './page-model'

/** What the settings pages show: the hubs this device drives, the first one's settings (`hub`), how to change
 *  them, and the page they make with this device's rows and the app's panels. */
export function useSettingsPage() {
  const hubs = useDaemonsStore(useShallow((s) => s.daemons.filter(isHub)))
  const hub = hubs.at(0)
  const listed = useMachineSettings(hub?.id ?? '')
  const mutation = useChangeSettings(hub?.id ?? '')
  const categories = useMemo(() => pageModel(listed.data, DEVICE_SPECS, PANEL_IDS), [listed.data])
  const change: Changer = { set: (key, value) => mutation.mutate({ [key]: value }), busy: mutation.isPending }
  return { hubs, hub, listed, change, changeError: mutation.error, categories }
}
