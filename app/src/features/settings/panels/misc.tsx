import { Link } from '@tanstack/react-router'
import { MonitorCheck } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { DevicesList } from '@/features/daemons/components/devices-list'
import { UsageList } from '@/features/daemons/components/usage-list'
import { ShareDevicesDialog } from '@/features/pairing/components/share-devices-dialog'
import type { MachineSettings } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'

/** Settings › Machines › Phones and browsers: the devices paired with each hub (revoking one), and a QR code that
 *  pairs another one with every daemon here. */
export function DevicesPanel({ hubs }: { hubs: Daemon[] }) {
  if (!hubs.length) return null
  return (
    <div className="flex flex-col gap-3">
      {hubs.map((d) => (
        <DevicesList key={d.id} daemonId={d.id} title={hubs.length > 1 ? d.name : null} />
      ))}
      <p className={ink.hint}>Show a QR code that pairs another phone or computer with every daemon here, without typing anything.</p>
      <ShareDevicesDialog />
      <p className={ink.hint}>
        A screen that is not paired shows a code and a QR at the daemon's address: let it in from here, after checking its match code.
      </p>
      <Button variant="outline" className="self-start" asChild>
        <Link to="/pair/approve">
          <MonitorCheck /> Approve a device
        </Link>
      </Button>
    </div>
  )
}

/** Settings › Advanced › Machine usage: what each hub's machines use. */
export function UsagePanel({ hubs }: { hubs: Daemon[] }) {
  return (
    <div className="flex flex-col gap-3">
      {hubs.map((d) => (
        <UsageList key={d.id} daemonId={d.id} title={hubs.length > 1 ? d.name : null} />
      ))}
    </div>
  )
}

/** Settings › Advanced › Set by the config file: the settings the hub's config file sets, read only, with the key
 *  to change there. */
export function LockedPanel({ settings }: { settings?: MachineSettings }) {
  const locked = settings?.settings.filter((s) => s.source === 'config_file') ?? []
  if (!locked.length) return <p className={ink.hint}>The config file sets none of these settings.</p>
  return (
    <ul className={`${look.list} flex flex-col`}>
      {locked.map((s) => (
        <li key={s.key} className="flex flex-wrap items-baseline justify-between gap-x-3 px-3 py-2">
          <span className={ink.label}>{s.label}</span>
          <span className={ink.meta}>
            <code className={ink.code}>{s.key}</code> = <code className={ink.code}>{JSON.stringify(s.value)}</code>
          </span>
        </li>
      ))}
    </ul>
  )
}
