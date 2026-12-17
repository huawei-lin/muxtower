import { Select } from '@/components/ui/select'
import { SettingRow } from '@/components/ui/setting-row'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import type { Daemon } from '@/lib/daemons/types'
import { useNodes } from '@/lib/daemons/use-nodes'

/** A machine the picker can name: its hub and, for a node, its name (the hub itself: none). */
export interface Picked {
  hub: string
  node?: string
}

const SEP = '\n'
const encode = ({ hub, node }: Picked) => `${hub}${SEP}${node ?? ''}`
const decode = (value: string): Picked => {
  const [hub, node] = value.split(SEP)
  return node ? { hub, node } : { hub }
}

/** Whether there is a choice: a hub with a node, or more than one hub. */
export function useHasChoice(hubs: Daemon[]): boolean {
  const nodes = useNodes(hubs.at(0)?.id ?? '').data ?? []
  return hubs.length > 1 || nodes.length > 0
}

/** One hub's machines as options: the hub, then its nodes (an offline one shown, not picked). */
function HubOptions({ hub, named }: { hub: Daemon; named: boolean }) {
  const me = useDaemonMe(hub.id).data
  const name = me?.machine_label ?? me?.daemon_name ?? hub.name
  const nodes = useNodes(hub.id).data ?? []
  const of = (machine: string) => (named ? `${machine} · ${hub.name}` : machine)
  return (
    <>
      <option value={encode({ hub: hub.id })}>{of(`${name} (hub)`)}</option>
      {nodes.map((n) => (
        <option key={n.name} value={encode({ hub: hub.id, node: n.name })} disabled={!n.online}>
          {of(n.online ? (n.label ?? n.name) : `${n.label ?? n.name} (offline)`)}
        </option>
      ))}
    </>
  )
}

/**
 * The machine a group's per-machine settings are of, first in the group (`SettingGroup` `picker`): every hub
 * this device drives and its nodes. One value for the whole page (`on`, with `hub` for another hub than the
 * first), so picking once moves every group; the hub-only rows stay the hub's.
 */
export function MachinePicker({ hubs, picked, onPick }: { hubs: Daemon[]; picked: Picked; onPick: (picked: Picked) => void }) {
  return (
    <SettingRow label="Machine">
      <Select aria-label="Machine" value={encode(picked)} onChange={(e) => onPick(decode(e.target.value))} className="w-48">
        {hubs.map((h) => (
          <HubOptions key={h.id} hub={h} named={hubs.length > 1} />
        ))}
      </Select>
    </SettingRow>
  )
}
