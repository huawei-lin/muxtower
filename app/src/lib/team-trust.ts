import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { TeamTrustSwitch } from '@/lib/api/types'
import { usePairedDaemons } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'

/**
 * A project's team trust (`teamtrust/` on the daemon): muxtower answers a session's workspace trust dialog for
 * the owner when the folder is in the project's own repository and runs nothing the team's folder does not. On
 * unless the owner turns it off; kept on the hub (the first daemon this device talks to, as the hand-off role).
 */
function useKeeper() {
  return usePairedDaemons()[0] ?? null
}

export const teamTrustKey = (daemonId: string, project: string) => daemonKey(daemonId, 'team-trust', project)

/** Whether team trust is on for `project`; asked only while `asking` (the project's menu is open). */
export function useTeamTrust(project: string, asking: boolean) {
  const keeper = useKeeper()
  return useQuery({
    queryKey: teamTrustKey(keeper?.id ?? '-', project),
    enabled: keeper !== null && asking,
    retry: false,
    staleTime: 10_000,
    queryFn: async (): Promise<TeamTrustSwitch> =>
      unwrap(await createDaemonClient(keeper!).GET('/v1/projects/{project}/team-trust', { params: { path: { project } } })),
  })
}

/** Turns a project's team trust on or off. */
export function useSaveTeamTrust() {
  const keeper = useKeeper()
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ project, enabled }: { project: string; enabled: boolean }) => {
      if (!keeper) throw new Error('No daemon to keep it')
      return unwrap(
        await createDaemonClient(keeper).PUT('/v1/projects/{project}/team-trust', { params: { path: { project } }, body: { enabled } }),
      )
    },
    onSuccess: (found, { project }) => {
      if (keeper) client.setQueryData<TeamTrustSwitch>(teamTrustKey(keeper.id, project), found)
    },
  })
}
