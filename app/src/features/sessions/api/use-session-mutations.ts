import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { check, unwrap } from '@/lib/api/client'
import type { CreateSession, ForkSession, ReconfigureSession, Session } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { forgetSessionAttachments } from '@/lib/attachment-drafts'
import { forgetHistory } from '@/lib/composer-history'

function usePatchCache(daemonId: string) {
  const queryClient = useQueryClient()
  return (session: Session) =>
    queryClient.setQueryData<Session[]>(daemonKey(daemonId, 'sessions'), (list) => list?.map((s) => (s.id === session.id ? session : s)))
}

export function useRuntimes(daemonId: string, enabled = true) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'runtimes'),
    enabled: enabled && client !== null,
    queryFn: async () => unwrap(await client!.GET('/v1/runtimes')),
    staleTime: 60_000,
  })
}

export function useFolders(daemonId: string, node: string | null, prefix: string, enabled = true) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'folders', node ?? '', prefix),
    enabled: enabled && client !== null,
    queryFn: async () =>
      unwrap(
        await client!.GET('/v1/folders', {
          params: { query: { prefix, ...(node ? { node } : {}) } },
        }),
      ).folders,
    placeholderData: keepPreviousData,
    staleTime: 10_000,
    retry: false,
  })
}

export function useCreateSession(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: CreateSession) =>
      unwrap(await client!.POST('/v1/sessions', { body: { ...body, headless: body.headless ?? false, args: body.args ?? [] } })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'runtimes') })
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'nodes') })
    },
    // On an error too: a 409 can come after it started (a headless thread whose first prompt was not sent), and
    // the list should show what runs.
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

export function useUpdateSession(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const patchCache = usePatchCache(daemonId)
  return useMutation({
    mutationFn: async (body: { name?: string; auto_approve?: boolean }) =>
      unwrap(await client!.PATCH('/v1/sessions/{session_id}', { params: { path: { session_id: sessionId } }, body })),
    onSuccess: patchCache,
  })
}

export function useTerminateSession(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => check(await client!.DELETE('/v1/sessions/{session_id}', { params: { path: { session_id: sessionId } } })),
    onSuccess: () => {
      forgetSessionAttachments(daemonId, sessionId)
      forgetHistory(daemonId, sessionId) // its messages sent from this browser's box go with it
      queryClient.setQueryData<Session[]>(daemonKey(daemonId, 'sessions'), (list) => list?.filter((s) => s.id !== sessionId))
    },
  })
}

/** Ends the session and keeps it to read under Archived; the list reloads to show it there. */
/** Stops what it is doing (`capabilities.interrupt`): its source's own way, else its runtime's keys. */
export function useInterruptSession(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () =>
      unwrap(await client!.POST('/v1/sessions/{session_id}/interrupt', { params: { path: { session_id: sessionId } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

export function useArchiveSession(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => check(await client!.POST('/v1/sessions/{session_id}/archive', { params: { path: { session_id: sessionId } } })),
    onSuccess: () => {
      forgetSessionAttachments(daemonId, sessionId)
      return queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') })
    },
  })
}

/** What a fresh start would tell the session after its clear (`GET …/fresh-start`), or why it cannot start one now
 *  (an `ApiError`, 409, its message the reason). Asked again each time the dialog opens. */
export function useFreshStartPreview(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'fresh-start', sessionId),
    enabled: client !== null,
    queryFn: async () =>
      unwrap(await client!.GET('/v1/sessions/{session_id}/fresh-start', { params: { path: { session_id: sessionId } } })),
    retry: false,
    gcTime: 0,
    staleTime: 0,
  })
}

/** Starts the session fresh (`POST …/fresh-start`): its clear typed, the handover once its new conversation
 *  has started; the session says `fresh_start` until then. */
export function useFreshStart(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () =>
      unwrap(await client!.POST('/v1/sessions/{session_id}/fresh-start', { params: { path: { session_id: sessionId } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

/** Branches the session's conversation into a new independent session (`POST …/fork`). */
export function useForkSession(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: ForkSession = {}) =>
      unwrap(await client!.POST('/v1/sessions/{session_id}/fork', { params: { path: { session_id: sessionId } }, body })),
    onSuccess: (created) => {
      queryClient.setQueryData<Session[]>(daemonKey(daemonId, 'sessions'), (list) =>
        list && !list.some((s) => s.id === created.id) ? [created, ...list] : list,
      )
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') })
    },
  })
}

/** Applies new launch options (permission mode, model, effort, extra args) to a session (`POST …/reconfigure`). */
export function useReconfigureSession(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: ReconfigureSession) =>
      unwrap(await client!.POST('/v1/sessions/{session_id}/reconfigure', { params: { path: { session_id: sessionId } }, body })),
    onSuccess: (updated) => {
      queryClient.setQueryData<Session[]>(daemonKey(daemonId, 'sessions'), (list) => list?.map((s) => (s.id === updated.id ? updated : s)))
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') })
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'conversation', sessionId) })
    },
  })
}
