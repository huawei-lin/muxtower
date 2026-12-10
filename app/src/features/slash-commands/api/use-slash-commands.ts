import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { SlashCommand } from '@/lib/api/types'
import { usePairedDaemons } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'

/** The daemon that keeps them: the first one this device talks to (the hub), as for the Inbox, whichever
 *  machine the session runs on. */
function useKeeper() {
  return usePairedDaemons()[0] ?? null
}

export const slashKey = (daemonId: string, runtime: string) => daemonKey(daemonId, 'slash-commands', runtime)

const NONE: SlashCommand[] = []
const FRESH_MS = 5_000

/** The slash commands the owner sent to sessions of `runtime` at least twice, from the hub, the most used
 *  first; none from a hub too old to keep them. `refresh` reads them again unless read in the last 5 s. */
export function useSlashCommands(runtime: string | undefined) {
  const keeper = useKeeper()
  const client = useQueryClient()
  const key = slashKey(keeper?.id ?? '-', runtime ?? '-')
  const query = useQuery({
    queryKey: key,
    enabled: keeper !== null && !!runtime,
    retry: false,
    queryFn: async (): Promise<SlashCommand[]> =>
      unwrap(await createDaemonClient(keeper!).GET('/v1/slash-commands', { params: { query: { runtime: runtime! } } })).commands,
  })
  return {
    commands: query.data ?? NONE,
    /** Read from the cache when called, so a closure kept from an earlier render reads the latest. */
    refresh: () => {
      const state = client.getQueryState(key)
      if (state?.fetchStatus === 'idle' && Date.now() - state.dataUpdatedAt > FRESH_MS)
        void client.refetchQueries({ queryKey: key, exact: true })
    },
  }
}

/** Forgets one: gone from the list at once (put back if the hub refuses). */
export function useForgetSlashCommand(runtime: string | undefined) {
  const keeper = useKeeper()
  const client = useQueryClient()
  const key = slashKey(keeper?.id ?? '-', runtime ?? '-')
  return useMutation({
    mutationFn: async (command: string) => {
      if (!keeper || !runtime) throw new Error('No daemon keeps them')
      const answer = await createDaemonClient(keeper).DELETE('/v1/slash-commands/{runtime}/{command}', {
        params: { path: { runtime, command } },
      })
      if (answer.response.status !== 404) unwrap(answer) // already gone: as wanted
    },
    onMutate: async (command) => {
      await client.cancelQueries({ queryKey: key })
      const before = client.getQueryData<SlashCommand[]>(key)
      client.setQueryData<SlashCommand[]>(key, (list) => list?.filter((c) => c.command !== command))
      return { before }
    },
    onError: (_, __, context) => client.setQueryData(key, context?.before),
  })
}
