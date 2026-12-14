import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { BellRing, Sparkles } from 'lucide-react'
import { useEffect, useState } from 'react'
import { create } from 'zustand'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { anySubscribed, pushSupport, subscribe } from '@/features/push/api/use-push'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { MachineSettings, SettingView } from '@/lib/api/types'
import { useDaemonsStore, useOwnDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { daemonKey } from '@/lib/query'

/** What this visit (an app start) shows atop the session list: decided once, kept in memory only. */
type Slot = { kind: 'push' } | { kind: 'offer'; daemon: Daemon; view: SettingView } | { kind: 'none' }
export const useVisit = create<{ slot?: Slot; done: boolean }>(() => ({ done: false }))

const paired = (d: Daemon) => d.token !== null && !d.rejected

/** Each hub's settings (the query the Settings page reads too), for a setting it offers (`offer`). */
function useOffered(daemons: Daemon[]): { ready: boolean; found?: { daemon: Daemon; view: SettingView } } {
  const results = useQueries({
    queries: daemons.map((d) => ({
      queryKey: daemonKey(d.id, 'settings', ''),
      queryFn: async (): Promise<MachineSettings> =>
        unwrap(await createDaemonClient({ url: d.url, token: d.token! }).GET('/v1/settings', { params: { query: { node: null } } })),
      retry: false,
    })),
  })
  const ready = results.every((r) => !r.isPending)
  for (const [i, r] of results.entries()) {
    const view = r.data?.settings.find((v) => v.offer)
    if (view) return { ready, found: { daemon: daemons[i], view } }
  }
  return { ready }
}

/**
 * The first visit's one banner atop the session list, the first that applies: getting notified on this device
 * (once per browser: when push works here, nothing is subscribed and it was never asked), else a setting a hub
 * offers once (the concierge, on a hub upgraded with it off). Never two at once, and one a visit: the other
 * waits for the next.
 */
export function FirstVisitPrompt() {
  const daemons = useOwnDaemons().filter(paired)
  const prompted = useDaemonsStore((s) => s.pushPrompted)
  const { slot, done } = useVisit()
  const pushHere = pushSupport() === 'ok' && daemons.length > 0 && !prompted
  const subscribed = useQuery({
    queryKey: ['push-any', daemons.map((d) => d.id)],
    enabled: pushHere && slot === undefined,
    queryFn: () => anySubscribed(daemons.map((d) => d.id)),
  })
  const offered = useOffered(slot === undefined ? daemons : [])
  useEffect(() => {
    if (slot !== undefined || daemons.length === 0) return
    if (pushHere && subscribed.isPending) return
    if (pushHere && subscribed.data === false) return useVisit.setState({ slot: { kind: 'push' } })
    if (!offered.ready) return
    useVisit.setState({ slot: offered.found ? { kind: 'offer', ...offered.found } : { kind: 'none' } })
  }, [slot, daemons.length, pushHere, subscribed.isPending, subscribed.data, offered.ready, offered.found])
  if (done || !slot || slot.kind === 'none') return null
  return (
    <div className="flex flex-col gap-2 p-3">
      {slot.kind === 'push' ? <PushPrompt daemons={daemons} /> : <OfferPrompt daemon={slot.daemon} view={slot.view} />}
    </div>
  )
}

const close = () => useVisit.setState({ done: true })

function PushPrompt({ daemons }: { daemons: Daemon[] }) {
  const [error, setError] = useState<string>()
  const answer = async (on: boolean) => {
    useDaemonsStore.getState().setPushPrompted()
    if (!on) return close()
    try {
      for (const d of daemons) await subscribe(createDaemonClient({ url: d.url, token: d.token! }), d.id)
      close()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  return (
    <Banner tone={error ? 'error' : 'info'}>
      <BellRing />
      <span className="min-w-0 flex-1">{error ?? 'Get notified on this device'}</span>
      <span className="flex shrink-0 gap-1">
        {error ? (
          <Button size="sm" variant="ghost" onClick={close}>
            Close
          </Button>
        ) : (
          <>
            <Button size="sm" onClick={() => void answer(true)}>
              Turn on
            </Button>
            <Button size="sm" variant="ghost" onClick={() => void answer(false)}>
              Not now
            </Button>
          </>
        )}
      </span>
    </Banner>
  )
}

/** "**{label}:** {help}" (its first letter lowercased after the colon), Turn on or Not now: either answer is
 *  stored on the hub, so no device offers it again. */
function OfferPrompt({ daemon, view }: { daemon: Daemon; view: SettingView }) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string>()
  const answer = async (on: boolean) => {
    try {
      const data = unwrap(
        await createDaemonClient({ url: daemon.url, token: daemon.token! }).PATCH('/v1/settings', {
          params: { query: { node: null } },
          body: { values: { [view.key]: on } },
        }),
      )
      queryClient.setQueryData(daemonKey(daemon.id, 'settings', ''), data)
      close()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }
  const help = view.help.charAt(0).toLowerCase() + view.help.slice(1)
  return (
    <Banner tone={error ? 'error' : 'info'}>
      <Sparkles />
      <span className="min-w-0 flex-1">
        {error ?? (
          <>
            <strong>{view.label}:</strong> {help}
          </>
        )}
      </span>
      <span className="flex shrink-0 gap-1">
        <Button size="sm" onClick={() => void answer(true)}>
          Turn on
        </Button>
        <Button size="sm" variant="ghost" onClick={() => void answer(false)}>
          Not now
        </Button>
      </span>
    </Banner>
  )
}
