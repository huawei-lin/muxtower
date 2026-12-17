import type { GroupView, MachineSettings, SettingView, SettingsLayout } from '@/lib/api/types'
import { APP_LAYOUT } from './app-layout'

/** A row this device keeps (its value in the browser, not on a daemon): in a group of the layout by id, or under
 *  This device where the hub has no such group. Its key is in the `device.*` namespace, which the daemon never uses. */
export interface DeviceRowSpec {
  key: `device.${string}`
  group: string
  label: string
  help?: string
  more?: boolean
}

export type PageRow = { kind: 'server'; view: SettingView } | { kind: 'device'; row: DeviceRowSpec }

export interface PageGroup {
  id: string
  title: string
  help: string
  category: string
  /** Rows of both kinds, this device's and every device's: each says which (`SettingRow` `scope`). */
  mixed: boolean
  rows: PageRow[]
  /** Under its More. */
  more: PageRow[]
  /** The app's own blocks in it, by id, those this app knows (`panels.tsx`). */
  panels: string[]
}

export interface PageCategory {
  id: string
  title: string
  help: string
  groups: PageGroup[]
}

/** Where a key the hub's layout does not place goes (a newer node's), as the daemon's `OTHER_GROUP`. */
export const OTHER_GROUP = 'advanced.other'
/** Where this device's own rows go when the layout has no group for them. */
export const DEVICE_GROUP = 'device.other'
export { MACHINE_CATEGORY } from './words'
import { MACHINE_CATEGORY } from './words'

export const rowKey = (row: PageRow) => (row.kind === 'server' ? row.view.key : row.row.key)
export const rowLabel = (row: PageRow) => (row.kind === 'server' ? row.view.label : row.row.label)
export const rowHelp = (row: PageRow) => (row.kind === 'server' ? row.view.help : (row.row.help ?? ''))

function group(view: GroupView): PageGroup {
  return { ...view, rows: [], more: [], panels: [] }
}

/**
 * The settings page: its categories, each its groups in page order, each its rows (the hub's, then this
 * device's), those under More and its panels. From the hub's layout where it sends one, else this app's own
 * (`APP_LAYOUT`) with the hub's rows in one "Machine settings" category by their section (an older hub). A row
 * with nothing to choose now (`hidden`) is not shown; a group with nothing in it, nor a category without groups.
 */
export function pageModel(data: MachineSettings | undefined, device: DeviceRowSpec[], panels: ReadonlySet<string>): PageCategory[] {
  const layout: SettingsLayout = data?.layout ?? APP_LAYOUT
  const groups = new Map(layout.groups.map((g) => [g.id, group(g)]))
  const categories: PageCategory[] = layout.categories.map((c) => ({ ...c, groups: [] }))
  const place = (row: PageRow, id: string, more: boolean) => (more ? groups.get(id)!.more : groups.get(id)!.rows).push(row)

  if (!data?.layout && data?.settings.length) {
    // An older hub: its rows by section, in a category of their own, first.
    categories.unshift({ id: MACHINE_CATEGORY, title: 'Machine settings', help: "This hub's own settings", groups: [] })
    for (const view of data.settings) {
      const id = `${MACHINE_CATEGORY}.${view.section}`
      if (!groups.has(id))
        groups.set(id, { ...group({ id, title: view.section, help: '', category: MACHINE_CATEGORY, mixed: false, panels: [] }) })
      if (!view.hidden) place({ kind: 'server', view }, id, false)
    }
  } else {
    for (const view of data?.settings ?? []) {
      if (view.hidden) continue
      if (!groups.has(OTHER_GROUP))
        groups.set(OTHER_GROUP, group({ id: OTHER_GROUP, title: 'Other', help: '', category: 'advanced', mixed: false, panels: [] }))
      place({ kind: 'server', view }, groups.has(view.group) ? view.group : OTHER_GROUP, view.more)
    }
  }
  for (const row of device) {
    if (!groups.has(row.group) && !groups.has(DEVICE_GROUP))
      groups.set(DEVICE_GROUP, group({ id: DEVICE_GROUP, title: 'This device', help: '', category: 'device', mixed: false, panels: [] }))
    place({ kind: 'device', row }, groups.has(row.group) ? row.group : DEVICE_GROUP, Boolean(row.more))
  }
  for (const g of groups.values()) {
    g.panels = layout.groups.find((l) => l.id === g.id)?.panels.filter((p) => panels.has(p)) ?? []
    if (!g.rows.length && !g.more.length && !g.panels.length) continue
    categories.find((c) => c.id === g.category)?.groups.push(g)
  }
  return categories.filter((c) => c.groups.length)
}

/** The category a key's row is in, and whether it is under its group's More: where a search for it lands. */
export function findRow(categories: PageCategory[], key: string): { category: string; group: string; more: boolean } | null {
  for (const c of categories)
    for (const g of c.groups) {
      if (g.rows.some((r) => rowKey(r) === key)) return { category: c.id, group: g.id, more: false }
      if (g.more.some((r) => rowKey(r) === key)) return { category: c.id, group: g.id, more: true }
    }
  return null
}

/** Changes waiting for a restart, for the one banner atop the page: how many, the first's label, and the machines
 *  they wait on (each loaded machine's). */
export function pendingOf(loaded: (MachineSettings | undefined)[]): { count: number; first: string; machines: string[] } | null {
  const each = loaded.filter((d) => d !== undefined).map((d) => ({ machine: d.machine, pending: d.settings.filter((s) => s.pending) }))
  const waiting = each.filter((m) => m.pending.length)
  if (!waiting.length) return null
  return {
    count: waiting.reduce((n, m) => n + m.pending.length, 0),
    first: waiting[0].pending[0].label,
    machines: waiting.map((m) => m.machine),
  }
}
