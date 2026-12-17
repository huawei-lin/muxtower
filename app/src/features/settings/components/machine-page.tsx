import { useNavigate } from '@tanstack/react-router'
import { Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { ink } from '@/components/ui/intents'
import { SettingGroup } from '@/components/ui/setting-group'
import { SettingRow } from '@/components/ui/setting-row'
import { Loading } from '@/components/ui/skeleton'
import { StatusDot } from '@/components/ui/status-dot'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { useRemoveNode } from '@/features/daemons/api/use-nodes'
import { AccountSettings } from '@/features/daemons/components/account-settings'
import { NodeAddress } from '@/features/daemons/components/node-address'
import { HubUpdate } from '@/features/daemons/components/hub-update'
import { MachineLabel } from '@/features/daemons/components/machine-label'
import { useDaemon, useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { useShallow } from 'zustand/react/shallow'
import { isHub } from '../panels/machines'
import { HUB_PANEL_IDS } from '../panels/registry'
import { useNodes } from '@/lib/daemons/use-nodes'
import { useChangeSettings, useMachineSettings } from '../api/use-settings'
import { pageModel } from '../model/page-model'
import { GroupView, type Changer } from './group-view'
import { RestartBanner } from './restart-banner'

const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : 'never')
const NO_PANELS: ReadonlySet<string> = new Set()

/**
 * Its settings, by group, each titled with its category. A node's: those that are its own (not the hub's for
 * every machine). A hub's (`hub`): all of them, with the blocks of that hub's own (search, voice, the dictionary,
 * the playbook, triggers…), its sub-pages opened for it: how a hub other than the first is set.
 */
function MachineSettingsView({ daemonId, node, hub }: { daemonId: string; node?: string; hub?: Daemon }) {
  const listed = useMachineSettings(daemonId, node)
  const mutation = useChangeSettings(daemonId, node)
  const hubs = useDaemonsStore(useShallow((s) => s.daemons.filter(isHub)))
  const groups = useMemo(() => {
    if (!listed.data) return []
    const shown = hub ? listed.data : { ...listed.data, settings: listed.data.settings.filter((s) => !s.hub_only) }
    return pageModel(shown, [], hub ? HUB_PANEL_IDS : NO_PANELS).flatMap((c) =>
      c.groups.map((g) => ({ ...g, title: `${c.title} · ${g.title}`, category: c.id })),
    )
  }, [listed.data, hub])
  if (listed.error) return <Banner tone="error">{listed.error.message}</Banner>
  if (!listed.data) return <Loading />
  const change: Changer = { set: (key, value) => mutation.mutate({ [key]: value }), busy: mutation.isPending }
  return (
    <>
      <RestartBanner loaded={[listed.data]} />
      {mutation.error ? <Banner tone="error">{mutation.error.message}</Banner> : null}
      {groups.map((g) => (
        <GroupView
          key={g.id}
          group={g}
          category={g.category}
          change={change}
          panelProps={hub ? { hubs, hub, settings: listed.data } : { hubs: [] }}
          hubParam={hub?.id}
        />
      ))}
    </>
  )
}

/**
 * Settings › Machines › ‹machine›: one machine of a hub, the hub itself or a computer joined to it. About it (its
 * state, version, address, an update, removing a node), its agents' accounts, and its settings: a node's own, a
 * hub's all (`MachineSettingsView`).
 */
export function MachinePage({ daemonId, machine }: { daemonId: string; machine: string }) {
  const me = useDaemonMe(daemonId)
  const nodes = useNodes(daemonId)
  const remove = useRemoveNode(daemonId)
  const navigate = useNavigate()
  const [confirm, setConfirm] = useState(false)
  const stored = useDaemon(daemonId)
  // A daemon this device is not paired with has nothing to ask (its queries never start).
  if (!stored) return <p className={ink.hint}>Unknown daemon: this device is not paired with it.</p>
  if (me.isPending || nodes.isPending) return <Loading />
  // The hub by its own name, or by the name this device gave it (a link from before Settings).
  const isHubMachine = machine === me.data?.daemon_name || (machine === stored?.name && !nodes.data?.some((n) => n.name === machine))
  const node = nodes.data?.find((n) => n.name === machine)
  if (!isHubMachine && !node) return <p className={ink.hint}>No machine named {machine} is joined to this hub.</p>
  const online = isHubMachine || Boolean(node?.online)
  const version = isHubMachine ? me.data?.version : node?.version
  const folder = isHubMachine ? me.data?.default_folder : node?.default_folder
  // What an action on its name (its key) says: its label, with the name, as the Name row shows them.
  const named = node?.label ? `${node.label} (${machine})` : machine
  return (
    <div className="flex flex-col gap-4">
      <SettingGroup title="About">
        <SettingRow label="Name" help="Shown in place of its name everywhere; its name stays its key">
          <MachineLabel
            daemonId={daemonId}
            name={isHubMachine ? (me.data?.daemon_name ?? machine) : machine}
            label={isHubMachine ? me.data?.machine_label : node?.label}
          />
        </SettingRow>
        <SettingRow label="Status" help={online ? undefined : `offline since ${when(node?.last_seen)}`}>
          <span className={`${ink.body} flex items-center gap-2`}>
            <StatusDot tone={online ? 'ok' : 'idle'} label={online ? 'Online' : 'Offline'} />
            {isHubMachine ? 'hub' : online ? 'online' : 'offline'}
          </span>
        </SettingRow>
        <SettingRow label="Version">
          <span className={ink.body}>{version ? `v${version}` : 'unknown'}</span>
        </SettingRow>
        {folder ? (
          <SettingRow label="New sessions in" wide>
            <code className={`${ink.codeMeta} min-w-0 break-all`}>{folder}</code>
          </SettingRow>
        ) : null}
      </SettingGroup>
      {isHubMachine ? (
        <HubUpdate daemonId={daemonId} />
      ) : node ? (
        <div className="flex flex-col gap-2">
          <NodeAddress daemonId={daemonId} node={node} />
          {node.update ? (
            <span className={ink.noteWarning}>
              Runs {node.version}; update it to {node.update}:{' '}
              <code className={`${ink.code} break-all`}>pipx install --force muxtower=={node.update}</code>
            </span>
          ) : null}
          <Button variant="ghost" size="sm" className="self-start" onClick={() => setConfirm(true)}>
            <Trash2 /> Remove {named}…
          </Button>
        </div>
      ) : null}
      {confirm ? (
        <ConfirmDialog
          weight="destructive"
          title={`Remove ${named}?`}
          description="Its sessions leave the lists, and it can only join again with a new code."
          action={
            <>
              <Trash2 /> Remove {named}
            </>
          }
          progress={remove}
          onConfirm={() =>
            remove.mutate(machine, { onSuccess: () => void navigate({ to: '/settings/$category', params: { category: 'machines' } }) })
          }
          onCancel={() => setConfirm(false)}
        />
      ) : null}
      <AccountSettings daemonId={daemonId} node={isHubMachine ? undefined : machine} />
      {online ? (
        <MachineSettingsView daemonId={daemonId} node={isHubMachine ? undefined : machine} hub={isHubMachine ? stored : undefined} />
      ) : null}
    </div>
  )
}
