import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { check, unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

export type LoginTarget = {
  daemonId: string
  node?: string
  runtime: string
  account: string
}

/** `LoginInput.text`'s maxLength in the contract (`openapi.json`; a test holds them equal). */
export const MAX_LOGIN_INPUT = 4096

const accountsKey = (daemonId: string, node?: string) => daemonKey(daemonId, 'accounts', node)

export function useAccountStatuses(daemonId: string, node: string | undefined, enabled: boolean) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: accountsKey(daemonId, node),
    queryFn: async ({ signal }) => unwrap(await client!.GET('/v1/accounts', { params: { query: { node } }, signal })),
    enabled: Boolean(client && enabled),
  })
}

export function useStartAccountLogin({ daemonId, node, runtime, account }: LoginTarget) {
  const client = useDaemonClient(daemonId)
  return useMutation({
    mutationFn: async () =>
      unwrap(await client!.POST('/v1/accounts/{runtime}/{account}/login', { params: { path: { runtime, account }, query: { node } } })),
  })
}

export function useAccountLoginScreen({ daemonId, node, runtime, account }: LoginTarget, attemptId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: daemonKey(daemonId, 'account-login', node, runtime, account, attemptId),
    queryFn: async ({ signal }) => {
      const screen = unwrap(
        await client!.GET('/v1/accounts/{runtime}/{account}/login/{attempt_id}', {
          params: { path: { runtime, account, attempt_id: attemptId }, query: { node } },
          cache: 'no-store',
          signal,
        }),
      )
      if (screen.status) void queryClient.invalidateQueries({ queryKey: accountsKey(daemonId, node) })
      return screen
    },
    enabled: Boolean(client),
    gcTime: 0,
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.status || query.state.error ? false : 1_000),
  })
}

export function useSendAccountLoginCode({ daemonId, node, runtime, account }: LoginTarget, attemptId: string) {
  const client = useDaemonClient(daemonId)
  return async (text: string) =>
    check(
      await client!.POST('/v1/accounts/{runtime}/{account}/login/{attempt_id}/input', {
        params: { path: { runtime, account, attempt_id: attemptId }, query: { node } },
        body: { text },
      }),
    )
}
