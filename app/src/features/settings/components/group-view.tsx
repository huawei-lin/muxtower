import { Link } from '@tanstack/react-router'
import { useState, type ReactNode } from 'react'
import { Landable } from '@/components/ui/landing'
import { SettingGroup, SettingMore } from '@/components/ui/setting-group'
import { SettingLink } from '@/components/ui/setting-link'
import { SettingRow, type SettingScope } from '@/components/ui/setting-row'
import type { SettingView } from '@/lib/api/types'
import { useControlSize } from '@/lib/use-control-size'
import { deviceRow } from '../model/device-rows'
import { SETTINGS_SLIDE } from '../model/slide'
import { rowKey, rowLabel, type PageGroup, type PageRow } from '../model/page-model'
import { panel, type Panel, type PanelProps } from '../panels/registry'
import { SettingControl, isWide } from './setting-control'

/** How a group changes a hub's setting: the change (null: back to the default) and whether one is on its way. */
export interface Changer {
  set: (key: string, value: unknown) => void
  busy: boolean
}

/** A hub's setting as a row: its control, Back to the default where it was set here, locked where the config file
 *  sets it. */
export function ServerRow({ view: s, change, scope }: { view: SettingView; change: Changer; scope?: SettingScope }) {
  const size = useControlSize()
  return (
    <SettingRow
      id={s.key}
      label={s.label}
      help={s.help}
      wide={isWide(s)}
      changed={s.source === 'app' ? { onReset: () => change.set(s.key, null) } : undefined}
      locked={s.source === 'config_file' ? { configKey: s.key } : undefined}
      // A switch nothing here can turn on (no agent installed and signed in): off, saying so.
      disabled={s.switch_off != null && s.value === s.switch_off && !s.switch_on && s.switch_none ? s.switch_none : undefined}
      scope={scope}
      size={size}
    >
      <SettingControl setting={s} busy={change.busy} onChange={(value) => change.set(s.key, value)} />
    </SettingRow>
  )
}

function Row({ row, change, mixed }: { row: PageRow; change: Changer; mixed: boolean }) {
  if (row.kind === 'server') return <ServerRow view={row.view} change={change} scope={mixed ? 'all' : undefined} />
  const Device = deviceRow(row.row.key)?.Row
  return Device ? <Device scope={mixed ? 'device' : undefined} /> : null
}

const always = () => true

/** A row that opens a panel's sub-page, with what is set there; none where the panel has nothing to show. */
function PanelLink({ panel: { id, title, Summary, useShown = always }, category, hub }: { panel: Panel; category: string; hub?: string }) {
  if (!useShown()) return null
  return (
    <SettingLink
      label={title}
      value={Summary ? <Summary /> : undefined}
      link={
        <Link
          to="/settings/$category/$page"
          params={{ category, page: id }}
          search={hub ? { hub } : {}}
          viewTransition={SETTINGS_SLIDE}
          aria-label={title}
        />
      }
    />
  )
}

/**
 * A group of the settings page: its rows (where it holds both this device's and every device's, each says which),
 * those under More, its sub-pages' panels as rows that open them; its other panels drawn as they are, after its rows
 * (or before its links, where it has no rows).
 */
export function GroupView({
  group: g,
  category,
  change,
  panelProps,
  hubParam,
  picker,
  landing,
}: {
  group: PageGroup
  /** The machine picker, on a group with per-machine rows (the page gives it where there is a choice). */
  picker?: ReactNode
  /** What a search lands on, where it is in this group: More is opened for it. */
  landing?: string
  category: string
  /** The hub its sub-pages are of, where not the first (a hub's machine page). */
  hubParam?: string
  change: Changer
  panelProps: PanelProps
}) {
  const all = [...g.rows, ...g.more]
  const mixed = all.some((r) => r.kind === 'server') && all.some((r) => r.kind === 'device')
  const panels = g.panels.map(panel).filter((p) => p !== undefined)
  const pages = panels.filter((p) => p.page)
  const drawn = panels.filter((p) => !p.page)
  // The last landing in its More: open for it, and kept open once the address drops it.
  const [opened, setOpened] = useState<string>()
  if (landing !== undefined && landing !== opened && g.more.some((r) => rowKey(r) === landing)) setOpened(landing)
  // A group of one block that titles itself (Diagnostics, its fold's own heading): that block alone.
  if (!all.length && !pages.length && drawn.length === 1 && drawn[0].titled) {
    const { Component } = drawn[0]
    return (
      <Landable id={g.id}>
        <Component {...panelProps} />
      </Landable>
    )
  }
  const blocks = drawn.length ? drawn.map(({ id, Component }) => <Component key={id} {...panelProps} />) : undefined
  return (
    <SettingGroup
      id={g.id}
      title={g.title}
      picker={picker}
      more={
        g.more.length ? (
          // Open, and opened again, for a landing on a row in it.
          <SettingMore key={opened ?? 'more'} labels={g.more.map(rowLabel)} defaultOpen={opened !== undefined}>
            {g.more.map((r) => (
              <Row key={rowKey(r)} row={r} change={change} mixed={mixed} />
            ))}
          </SettingMore>
        ) : undefined
      }
      // With rows of its own, its blocks come after them; else first (Machines: the machines, then Join a computer).
      before={all.length ? undefined : blocks}
      after={all.length ? blocks : undefined}
    >
      {g.rows.map((r) => (
        <Row key={rowKey(r)} row={r} change={change} mixed={mixed} />
      ))}
      {pages.map((p) => (
        <PanelLink key={p.id} panel={p} category={category} hub={hubParam} />
      ))}
    </SettingGroup>
  )
}
