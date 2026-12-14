import { useMemo } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { MachineSettings } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { useChangeSettings, useMachineSettings } from '../api/use-settings'
import type { Changer } from '../components/group-view'
import { isHub } from '../panels/machines'
import { PANEL_IDS } from '../panels/registry'
import { DEVICE_SPECS } from './device-rows'
import { pageModel } from './page-model'

/**
 * A hub's settings with a node's in place of its own per-machine ones (those not `hub_only`): what the page shows
 * while the picker is on that node. The hub's layout places them; the hub-only ones stay the hub's.
 */
export function onMachine(hub: MachineSettings, node: MachineSettings): MachineSettings {
  return {
    ...hub,
    settings: [...hub.settings.filter((s) => s.hub_only), ...node.settings.filter((s) => !s.hub_only)],
  }
}

/**
 * What the settings pages show: the hubs this device drives, one hub's settings (`hub`: the one named by
 * `hubId`, else the first), its per-machine ones of the machine `on` names where it is a node (the picker), how
 * to change them (each on the machine it came from), and the page they make with this device's rows and the
 * app's panels. `unknown`: `hubId` names no hub this device drives.
 */
export function useSettingsPage(hubId?: string, on?: string) {
  const hubs = useDaemonsStore(useShallow((s) => s.daemons.filter(isHub)))
  const hub = hubId ? hubs.find((h) => h.id === hubId) : hubs.at(0)
  const listed = useMachineSettings(hub?.id ?? '')
  const mutation = useChangeSettings(hub?.id ?? '')
  // `on` unset: the same query as the hub's (one request).
  const nodeListed = useMachineSettings(hub?.id ?? '', on)
  const nodeMutation = useChangeSettings(hub?.id ?? '', on)
  const shown = useMemo(
    () =>
      on && listed.data && nodeListed.data
        ? onMachine(listed.data, nodeListed.data)
        : on && listed.data
          ? { ...listed.data, settings: listed.data.settings.filter((s) => s.hub_only) }
          : listed.data,
    [on, listed.data, nodeListed.data],
  )
  const categories = useMemo(() => pageModel(shown, DEVICE_SPECS, PANEL_IDS), [shown])
  const nodeKeys = useMemo(
    () => new Set(on ? (nodeListed.data?.settings ?? []).filter((s) => !s.hub_only).map((s) => s.key) : []),
    [on, nodeListed.data],
  )
  const change: Changer = {
    set: (key, value) => (nodeKeys.has(key) ? nodeMutation : mutation).mutate({ [key]: value }),
    busy: mutation.isPending || nodeMutation.isPending,
  }
  return {
    hubs,
    hub,
    unknown: Boolean(hubId && !hub),
    listed,
    /** The node's own, while `on` names one: its error says why its rows are not shown. */
    nodeListed: on ? nodeListed : undefined,
    /** What waits for a restart, on each machine whose settings are loaded. */
    loaded: [listed.data, on ? nodeListed.data : undefined].filter((d) => d !== undefined),
    change,
    changeError: mutation.error ?? nodeMutation.error,
    categories,
  }
}
