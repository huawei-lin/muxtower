import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, unwrap } from '@/lib/api/client'
import type { Continuation } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

const PROGRESS_MS = 500 // how often a run's progress is read while it runs

/** A run the daemon goes on with in the background: followed by GET until it is done or failed. */
export const inFlight = (step: Continuation['step'] | undefined) => step === 'closing' || step === 'starting'

/** A POST that may have reached the daemon and be running: a gateway in front gave up on it (502, 504), or its
 *  answer was lost on the way (no answer at all). */
export const maybeRunning = (error: unknown) => !(error instanceof ApiError) || error.status === 502 || error.status === 504

const continueKey = (daemonId: string, sessionId: string) => daemonKey(daemonId, 'continue', sessionId)

/** Whether a Remote Control session (the Claude app's, claude.ai's) can be continued in a terminal, its
 *  transcript looked for on its machine (and if not, why); while a run goes, how far it got: read again while
 *  `running` (its POST waits), and while `follow`ing a run the daemon goes on with, until it is done or failed. */
export function useContinueCheck(daemonId: string, sessionId: string, running: boolean, follow = false) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: continueKey(daemonId, sessionId),
    enabled: client !== null,
    queryFn: async () => unwrap(await client!.GET('/v1/sessions/{session_id}/continue', { params: { path: { session_id: sessionId } } })),
    refetchInterval: (query) => (running || (follow && inFlight(query.state.data?.step)) ? PROGRESS_MS : false),
    staleTime: 0,
  })
}

/** Continue in terminal: closed in the Claude app (archived on the account), then resumed in a pane on its
 *  machine. Its answer comes at once: how far it got (`closing`, `starting`: followed by `useContinueCheck`), or
 *  how it ended: `done` (the pane session's id), or `failed` (why; `retry`: run it again to start the pane). A
 *  409 says why it could not begin. `waitForApp`: archive it even while the Claude
 *  app has it open (`Continuation.app_open`), and wait for the app to let go. */
export function useContinueInTerminal(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (waitForApp: boolean | void) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/continue', {
          params: { path: { session_id: sessionId } },
          body: { wait_for_app: waitForApp === true },
        }),
      ),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') })
      void queryClient.invalidateQueries({ queryKey: continueKey(daemonId, sessionId) })
    },
  })
}
