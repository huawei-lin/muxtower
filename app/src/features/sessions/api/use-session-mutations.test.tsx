import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { attachmentDraft, emptyDraft, saveAttachments } from '@/lib/attachment-drafts'
import { daemonKey } from '@/lib/query'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useArchiveSession, useCreateSession } from './use-session-mutations'

it('archives a session on its daemon and reloads the list', async () => {
  const daemon = addDaemon()
  const key = `${daemon.id}/s1`
  const upload = new AbortController()
  saveAttachments(key, {
    ...emptyDraft(),
    files: [{ key: 'test', file: new File(['data'], 'report.txt'), status: 'uploading', sent: 0, upload }],
  })
  let archived = false
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/archive`, () => {
      archived = true
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1' } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useArchiveSession(daemon.id, 's1'), { wrapper })

  result.current.mutate()
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(archived).toBe(true)
  expect(upload.signal.aborted).toBe(true)
  expect(attachmentDraft(key)).toBeUndefined()
  expect(queryClient.getQueryState(daemonKey(daemon.id, 'sessions'))?.isInvalidated).toBe(true)
})

it('reloads the list when a start fails too: a headless thread may run though its first prompt was not sent', async () => {
  const daemon = addDaemon()
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json({ detail: 'started t1, but its first prompt was not sent (offline): send it there' }, { status: 409 }),
    ),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [] as Session[])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useCreateSession(daemon.id), { wrapper })

  result.current.mutate({ runtime: 'codex', headless: true, prompt: 'Fix the build' } as Parameters<typeof result.current.mutate>[0])
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect(queryClient.getQueryState(daemonKey(daemon.id, 'sessions'))?.isInvalidated).toBe(true)
})
