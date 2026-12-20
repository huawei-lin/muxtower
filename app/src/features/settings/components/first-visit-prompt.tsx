import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { BellRing, ImageDown, Sparkles } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { create } from 'zustand'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { anySubscribed, pushSupport, subscribe } from '@/features/push/api/use-push'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { MachineSettings, SettingView, VendorMarks } from '@/lib/api/types'
import { useDaemonsStore, useOwnDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { useSetVendorMarks, useVendorMarks } from '@/lib/daemons/use-vendor-marks'
import { useFirstUseTip } from '@/lib/use-first-use-tip'
import { daemonKey } from '@/lib/query'

/** What this visit (an app start) shows atop the session list: decided once, kept in memory only. */
type Slot = { kind: 'push' } | { kind: 'offer'; daemon: Daemon; view: SettingView } | { kind: 'logos'; daemon: Daemon } | { kind: 'none' }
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

/** Whether a hub's vendor logos are worth a prompt: switched on (by the owner, or by default on a hub that was
 *  never told) and not one downloaded. Some downloaded: nothing to ask (Settings has the rest). */
export function wantsLogos(marks: VendorMarks | undefined): boolean {
  return Boolean(marks?.enabled && Object.keys(marks.logos).length === 0)
}

/** Each hub's vendor logos (the query Settings and every agent mark read), for the first that wants them. A hub
 *  too old to know them, or the demo without its `?logos` knob, answers an error: no prompt. */
function useWantLogos(daemons: Daemon[]): { ready: boolean; found?: Daemon } {
  const results = useQueries({
    queries: daemons.map((d) => ({
      queryKey: daemonKey(d.id, 'vendor-marks'),
      queryFn: async (): Promise<VendorMarks> =>
        unwrap(await createDaemonClient({ url: d.url, token: d.token! }).GET('/v1/runtimes/marks')),
      retry: false,
    })),
  })
  const ready = results.every((r) => !r.isPending)
  const i = results.findIndex((r) => wantsLogos(r.data))
  return i < 0 ? { ready } : { ready, found: daemons[i] }
}

/** The prompt to download vendor logos, once per browser: Dismiss (or a download that brings one) and it never
 *  shows here again. Kept on this device (`useFirstUseTip`), as push's answer is: the hub has no place for it,
 *  and Settings keeps its own "No logos downloaded yet" line for anyone who changes their mind. */
export const LOGOS_TIP = 'vendor-logos'

/**
 * The first visit's one banner atop the session list, the first that applies: getting notified on this device
 * (once per browser: when push works here, nothing is subscribed and it was never asked), else a setting a hub
 * offers once (the concierge, on a hub upgraded with it off), else downloading vendor logos (on, none downloaded,
 * never dismissed here). Never two at once, and one a visit: the other waits for the next. The demo asks for no
 * permission and offers no setting: only the logos prompt, and only behind its `?logos` knob.
 */
export function FirstVisitPrompt() {
  const daemons = useOwnDaemons().filter(paired)
  const prompted = useDaemonsStore((s) => s.pushPrompted)
  const { slot, done } = useVisit()
  const [logosAsk, logosDone] = useFirstUseTip(LOGOS_TIP)
  const demo = import.meta.env.MODE === 'demo'
  const pushHere = !demo && pushSupport() === 'ok' && daemons.length > 0 && !prompted
  const subscribed = useQuery({
    queryKey: ['push-any', daemons.map((d) => d.id)],
    enabled: pushHere && slot === undefined,
    queryFn: () => anySubscribed(daemons.map((d) => d.id)),
  })
  const offered = useOffered(slot === undefined && !demo ? daemons : [])
  const logos = useWantLogos(slot === undefined && logosAsk ? daemons : [])
  useEffect(() => {
    if (slot !== undefined || daemons.length === 0) return
    if (pushHere && subscribed.isPending) return
    if (pushHere && subscribed.data === false) return useVisit.setState({ slot: { kind: 'push' } })
    if (!offered.ready) return
    if (offered.found) return useVisit.setState({ slot: { kind: 'offer', ...offered.found } })
    if (!logos.ready) return
    useVisit.setState({ slot: logos.found ? { kind: 'logos', daemon: logos.found } : { kind: 'none' } })
  }, [slot, daemons.length, pushHere, subscribed.isPending, subscribed.data, offered.ready, offered.found, logos.ready, logos.found])
  if (done || !slot || slot.kind === 'none') return null
  if (slot.kind === 'logos') return logosAsk ? <LogosPrompt daemon={slot.daemon} onDone={logosDone} /> : null
  return <Row>{slot.kind === 'push' ? <PushPrompt daemons={daemons} /> : <OfferPrompt daemon={slot.daemon} view={slot.view} />}</Row>
}

const Row = ({ children }: { children: ReactNode }) => <div className="flex flex-col gap-2 p-3">{children}</div>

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

/** Download runs the hub's own fetch, the one Settings' "Download missing logos" runs (the pinned files, checked
 *  by their sha256): its progress and its error show here as there. It goes for good once a logo is downloaded,
 *  on Dismiss, or when the logos are switched off (it waits while they are, and comes back if switched on again
 *  this visit, until dismissed). */
function LogosPrompt({ daemon, onDone }: { daemon: Daemon; onDone: () => void }) {
  const { data } = useVendorMarks(daemon.id)
  const change = useSetVendorMarks(daemon.id)
  if (!wantsLogos(data) && !change.isPending) return null
  const error = change.isError ? 'Could not download the logos.' : change.isSuccess ? data?.error : null
  const download = () =>
    change.mutate(true, {
      onSuccess: (marks) => {
        if (!wantsLogos(marks) || !marks.error) onDone() // a logo came, or none is to be had: nothing left to ask
      },
    })
  return (
    <Row>
      <Banner tone={error ? 'error' : 'info'} aria-label="Vendor logos">
        <ImageDown />
        <span className="min-w-0 flex-1">
          {change.isPending ? 'Downloading logos…' : (error ?? 'Vendor logos are on, but none are downloaded yet.')}
        </span>
        <span className="flex shrink-0 gap-1">
          <Button size="sm" disabled={change.isPending} onClick={download}>
            {error ? 'Try again' : 'Download'}
          </Button>
          <Button size="sm" variant="ghost" disabled={change.isPending} onClick={onDone}>
            Dismiss
          </Button>
        </span>
      </Banner>
    </Row>
  )
}
