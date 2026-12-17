import { KeyRound, Plus, Trash2 } from 'lucide-react'
import { createContext, useContext, useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { EmptyState } from '@/components/ui/empty-state'
import { ink, look } from '@/components/ui/intents'
import { StatusDot } from '@/components/ui/status-dot'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { PresetWarning } from '@/features/daemons/components/preset-warning'
import { UpdateNoticeLine } from '@/features/daemons/components/update-notice'
import { AddDaemonDialog } from '@/features/pairing/components/add-daemon-dialog'
import { ApiError } from '@/lib/api/client'
import { useStreamStatus } from '@/lib/api/streams'
import { useDaemonsStore, useOwnDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'

function useStatus(daemon: Daemon) {
  const me = useDaemonMe(daemon.id)
  const stream = useStreamStatus((s) => s.status[daemon.id])
  if (!daemon.token) return { tone: 'idle', text: 'Not paired' } as const
  if (daemon.rejected) return { tone: 'error', text: 'This device was removed: pair again' } as const
  if (stream === 'blocked' || (me.error instanceof ApiError && me.error.blockedByGate))
    return { tone: 'warn', text: 'Behind a sign-in page: open the daemon and sign in' } as const
  if (me.isError) return { tone: 'error', text: 'Unreachable' } as const
  if (me.isPending) return { tone: 'idle', text: 'Connecting…' } as const
  if (stream !== 'open') return { tone: 'warn', text: `Connected as ${me.data.token_name} · live updates off` } as const
  return { tone: 'ok', text: `Connected as ${me.data.token_name}` } as const
}

/** A daemon this device is paired with: its status, name and address; pairing again where it was never paired or
 *  removed this device; forgetting it here (confirmed); a quiet line about a newer muxtower. */
function DaemonHere({ daemon, onPair }: { daemon: Daemon; onPair: () => void }) {
  const status = useStatus(daemon)
  const remove = useDaemonsStore((s) => s.remove)
  const [forget, setForget] = useState(false)
  const paired = !!daemon.token && !daemon.rejected
  return (
    <li className="flex flex-col gap-1.5 px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <StatusDot tone={status.tone} label={status.text} />
        <span className="flex min-w-40 flex-1 flex-col">
          <span className={`${ink.strong} truncate`}>{daemon.name}</span>
          <span className={`${ink.hint} truncate`}>{status.text}</span>
          <span className={`${ink.codeMeta} truncate`}>{daemon.url}</span>
        </span>
        <span className="ml-auto flex shrink-0 items-center gap-1">
          {paired ? null : (
            <Button size="sm" onClick={onPair}>
              <KeyRound /> Enter pairing code
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={() => setForget(true)} aria-label={`Forget ${daemon.name} on this device`}>
            <Trash2 /> Forget
          </Button>
        </span>
      </div>
      {paired ? (
        <div className="empty:hidden">
          <UpdateNoticeLine daemonId={daemon.id} />
        </div>
      ) : null}
      {forget ? (
        <ConfirmDialog
          weight="normal"
          title={`Forget ${daemon.name} on this device?`}
          description="Its sessions leave this device's lists; pairing again brings them back."
          action={
            <>
              <Trash2 /> Forget
            </>
          }
          onConfirm={() => remove(daemon.id)}
          onCancel={() => setForget(false)}
        />
      ) : null}
    </li>
  )
}

const OpenPairing = createContext<(target: { url?: string }) => void>(() => {})

/** The first successful claim reloads the settings panel. Keep the dialog and any failed
 *  targets above that loading boundary until the user closes it. */
export function PairingHost({ children }: { children: ReactNode }) {
  const [adding, setAdding] = useState<{ url?: string } | null>(null)
  return (
    <OpenPairing.Provider value={setAdding}>
      {children}
      {adding && <AddDaemonDialog open onOpenChange={(open) => !open && setAdding(null)} initialUrl={adding.url} />}
    </OpenPairing.Provider>
  )
}

/** Settings › This device › Daemons on this device: each daemon this device is paired with, and adding one. */
export function DaemonsHere() {
  const daemons = useOwnDaemons()
  const setAdding = useContext(OpenPairing)
  return (
    <div className="flex flex-col gap-2">
      <PresetWarning />
      {daemons.length ? (
        <ul className={`${look.list} flex flex-col`}>
          {daemons.map((d) => (
            <DaemonHere key={d.id} daemon={d} onPair={() => setAdding({ url: d.url })} />
          ))}
        </ul>
      ) : (
        <EmptyState title="No daemons yet">
          Run <code className={ink.code}>muxtower pair</code> where your agents run, then tap Add.
        </EmptyState>
      )}
      <Button size="sm" variant="secondary" className="self-start" onClick={() => setAdding({})}>
        <Plus /> Add a daemon
      </Button>
    </div>
  )
}
