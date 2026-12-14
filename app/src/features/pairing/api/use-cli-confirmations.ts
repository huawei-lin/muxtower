import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import type { CliConfirmation } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

export const confirmationsKey = (daemonId: string) => daemonKey(daemonId, 'cli-confirmations')

/**
 * What the muxtower command on a daemon's machine asks that waits for the owner (a pairing code, joining or
 * leaving a hub, revoking a device), oldest first. Read often while shown: the command waits in a terminal.
 */
export function useCliConfirmations(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: confirmationsKey(daemonId),
    enabled: client !== null,
    retry: false,
    refetchInterval: 5_000,
    queryFn: async (): Promise<CliConfirmation[]> => unwrap(await client!.GET('/v1/confirmations')),
  })
}

/** Allows (it is done then, by the daemon) or denies one; how it went comes back. */
export function useDecideConfirmation(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, allow }: { id: string; allow: boolean }): Promise<CliConfirmation> => {
      const path = { params: { path: { confirmation_id: id } } }
      return unwrap(
        allow
          ? await client!.POST('/v1/confirmations/{confirmation_id}/allow', path)
          : await client!.POST('/v1/confirmations/{confirmation_id}/deny', path),
      )
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: confirmationsKey(daemonId) }),
  })
}
