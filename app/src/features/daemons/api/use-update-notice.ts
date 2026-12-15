import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { UpdateNotice, UpdateRun, UpdateState } from '@/lib/api/types'
import { usePairedDaemons } from '@/lib/daemons/store'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

const CHECK_MS = 30 * 60_000 // the daemon asks PyPI once a day: half an hour is plenty
const RUN_MS = 2_000 // while the hub updates itself: its progress, then whether it is back

/** An update the hub runs on itself, not finished yet (it is down for a moment while it restarts). */
export function openRun(run: UpdateRun | null | undefined): boolean {
  return Boolean(run && run.state !== 'done' && run.state !== 'failed')
}

/** Whether a newer muxtower is worth mentioning for this daemon (null: nothing to say). A daemon too old to
 *  know answers an error: nothing is shown. */
export function useUpdateNotice(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'update'),
    enabled: client !== null,
    retry: false,
    refetchInterval: CHECK_MS,
    queryFn: async (): Promise<UpdateState> => unwrap(await client!.GET('/v1/update')),
    select: (state) => state.notice ?? null,
  })
}

/** All the hub says about updates: the notice, a newer release it could install itself (`available`), and the
 *  update it runs or ran (`run`), asked every 2 s while one is open: through the restart too, when the hub does
 *  not answer for a few seconds, until it answers again and says how it went. The hub's machine page reads it:
 *  where the hub's last look on PyPI is over an hour old (`stale`), reading it asks the hub to look now
 *  (`POST /v1/update/check`), so a release out since then shows at once, not after the hub's daily look. A hub
 *  too old for that answers an error there: what it said stands. Nothing here limits how often it asks (several
 *  tabs, a refetch each half hour): that is the hub's own lock and once-a-minute limit (`CHECK_NOW_EVERY`), which
 *  must stay however cheap a check looks. */
export function useUpdateState(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'update'),
    enabled: client !== null,
    retry: false,
    refetchInterval: (query) => (openRun(query.state.data?.run) ? RUN_MS : CHECK_MS),
    refetchIntervalInBackground: true,
    queryFn: async (): Promise<UpdateState> => {
      const state = unwrap(await client!.GET('/v1/update'))
      if (!state.enabled || !state.stale || openRun(state.run)) return state
      const checked = await client!.POST('/v1/update/check')
      return checked.data ?? state
    },
  })
}

/** "Check for updates": the hub looks on PyPI now (at most once a minute: inside it, its last answer). */
export function useCheckForUpdates(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await client!.POST('/v1/update/check')),
    onSuccess: (state) => queryClient.setQueryData(daemonKey(daemonId, 'update'), state),
  })
}

/** Asks the hub to install `version` and start again on it. */
export function useInstallUpdate(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (version: string) => unwrap(await client!.POST('/v1/update/install', { body: { version } })),
    onSuccess: (run) =>
      queryClient.setQueryData(daemonKey(daemonId, 'update'), (state: UpdateState | undefined) => (state ? { ...state, run } : state)),
  })
}

/** Hides it on every device for 7 days (or until a newer important release), at once here. */
export function useDismissUpdate(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await client!.POST('/v1/update/dismiss')),
    onSuccess: (state) => queryClient.setQueryData(daemonKey(daemonId, 'update'), state),
  })
}

/** The first daemon of this device's own with something to say: the Settings entry's small dot. */
export function useAnyUpdateNotice(): { name: string; notice: UpdateNotice } | null {
  const daemons = usePairedDaemons().filter((d) => !d.via)
  return useQueries({
    queries: daemons.map((d) => ({
      queryKey: daemonKey(d.id, 'update'),
      retry: false,
      refetchInterval: CHECK_MS,
      queryFn: async (): Promise<UpdateState> => unwrap(await createDaemonClient(d).GET('/v1/update')),
    })),
    combine: (results) => {
      const i = results.findIndex((r) => r.data?.notice)
      return i < 0 ? null : { name: daemons[i]!.name, notice: results[i]!.data!.notice! }
    },
  })
}
