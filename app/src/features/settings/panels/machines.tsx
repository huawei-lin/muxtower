import { Link } from '@tanstack/react-router'
import { Check, Copy, MonitorSmartphone } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { SettingGroup } from '@/components/ui/setting-group'
import { SettingLink } from '@/components/ui/setting-link'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { useJoinCode } from '@/features/daemons/api/use-nodes'
import { countsOf, machineSessions } from '@/features/daemons/model/machine-sessions'
import { useDaemonSessions } from '@/features/sessions/api/use-sessions'
import { codesLimited } from '@/lib/api/pair-code'
import { useNodes } from '@/lib/daemons/use-nodes'
import type { Daemon } from '@/lib/daemons/types'
import { SETTINGS_SLIDE } from '../model/slide'

/** The paired hubs this device drives (its own, not reached through another): the Machines panels list each. */
export const isHub = (d: Daemon) => !d.via && !!d.token && !d.rejected

/** One hub's machines: itself, then each computer joined to it, a row each that opens its page (Machines ›
 *  ‹machine›): online or not, its version, an update to install, its sessions. */
function HubMachines({ daemon, titled }: { daemon: Daemon; titled: boolean }) {
  const me = useDaemonMe(daemon.id).data
  const own = countsOf((useDaemonSessions(daemon.id).data ?? []).filter((s) => !s.node))
  const nodes = useNodes(daemon.id).data ?? []
  const hub = me?.daemon_name ?? daemon.name
  const link = (machine: string) => (
    <Link
      to="/settings/machines/$daemonId/$machine"
      params={{ daemonId: daemon.id, machine }}
      viewTransition={SETTINGS_SLIDE}
      aria-label={`${machine}: its page`}
    />
  )
  const rows = (
    <>
      <SettingLink
        label={`${me?.machine_label ?? hub} · hub`}
        value={[me?.version ? `v${me.version}` : null, machineSessions(own.sessions, own.archived)].filter(Boolean).join(' · ')}
        link={link(hub)}
      />
      {me?.lan_warnings?.map((warning) => (
        <p key={warning} role="alert" className={`${ink.warning} break-words px-4 pb-3`}>
          {warning}
        </p>
      ))}
      {nodes.map((n) => (
        <SettingLink
          key={n.name}
          label={n.label ?? n.name}
          value={[
            n.online ? null : 'offline',
            n.version ? `v${n.version}` : null,
            n.update ? 'update available' : null,
            machineSessions(n.sessions, n.archived),
          ]
            .filter(Boolean)
            .join(' · ')}
          link={link(n.name)}
        />
      ))}
    </>
  )
  return titled ? <SettingGroup title={daemon.name}>{rows}</SettingGroup> : <div className={`${look.list} flex flex-col`}>{rows}</div>
}

/** Settings › Machines: every paired hub's machines (titled by the hub where there are several). */
export function MachinesPanel({ hubs }: { hubs: Daemon[] }) {
  if (!hubs.length) return <p className={ink.hint}>No daemon is paired with this device yet: add one under This device.</p>
  return (
    <div className="flex flex-col gap-3">
      {hubs.map((d) => (
        <HubMachines key={d.id} daemon={d} titled={hubs.length > 1} />
      ))}
    </div>
  )
}

function Join({ daemon, titled }: { daemon: Daemon; titled: boolean }) {
  const join = useJoinCode(daemon.id)
  const [copied, setCopied] = useState(false)
  const command = join.data ? `muxtower pair --join ${daemon.url} --code ${join.data.code}` : null
  return (
    <section className="flex flex-col gap-2" aria-label={titled ? `Join ${daemon.name}` : undefined}>
      {titled ? <h2 className={ink.eyebrow}>{daemon.name}</h2> : null}
      {join.error ? <Banner tone="error">No join code: {codesLimited(join.error) ?? join.error.message}</Banner> : null}
      {command ? (
        <div className={`${ink.body} ${look.panel} flex flex-col gap-1.5 p-3`}>
          <p>On that computer, with muxtower installed, run:</p>
          <div className="flex items-start gap-2">
            <code className={`${ink.codeSmall} min-w-0 flex-1 break-all`}>{command}</code>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Copy the command"
              onClick={() =>
                void navigator.clipboard?.writeText(command).then(
                  () => setCopied(true),
                  () => setCopied(false),
                )
              }
            >
              {copied ? <Check /> : <Copy />}
            </Button>
          </div>
          <p className={ink.meta}>
            The code works once, until {new Date(join.data!.expires_at).toLocaleTimeString()}. If a sign-in gate is in front of this daemon,
            give that computer its token first: <code className={ink.code}>[hub] headers</code> in its config.
          </p>
        </div>
      ) : (
        <Button variant="secondary" size="sm" className="self-start" disabled={join.isPending} onClick={() => join.mutate()}>
          <MonitorSmartphone /> Make a join code
        </Button>
      )}
    </section>
  )
}

/** Settings › Machines › Join a computer: a one-time code and the command to run on that computer, which then
 *  joins the hub; its sessions are listed and driven through it. */
export function JoinPanel({ hubs }: { hubs: Daemon[] }) {
  if (!hubs.length) return <p className={ink.hint}>Pair this device with a daemon first.</p>
  return (
    <div className="flex flex-col gap-4">
      <p className={ink.hint}>
        Another computer running muxtower can join a hub: its sessions show here too, with no address of its own needed.
      </p>
      {hubs.map((d) => (
        <Join key={d.id} daemon={d} titled={hubs.length > 1} />
      ))}
    </div>
  )
}
