import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useHideSession, useMarkRead, useSendRead, useSessionAutoRead, useSessionNotify } from './use-session-marks'

it('tells the daemon and shows the session read at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/read`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', unread: true } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useMarkRead(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', read: true })
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ read: true }])
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0].unread).toBe(false)
})

it('marks read without drawing its caller again as the request starts and ends', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/read`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', unread: true } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  let renders = 0
  const { result } = renderHook(
    () => {
      renders += 1
      return useSendRead()
    },
    { wrapper },
  )
  result.current({ daemonId: daemon.id, sessionId: 's1', read: true })
  await waitFor(() => expect(bodies).toEqual([{ read: true }]))
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0].unread).toBe(false)
  await waitFor(() => expect(queryClient.getMutationCache().getAll()[0]?.state.status).toBe('success'))
  expect(renders).toBe(1)
})

it('hides a session on its daemon and in the list at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/hide`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', hidden: false, listing: 'listed' } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useHideSession(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', hidden: true })
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0]).toMatchObject({ hidden: true, listing: 'hidden' })
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ hidden: true }])
})

it('sets which notifications a session sends, on its daemon and in the list at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.put(`${DAEMON_URL}/v1/sessions/s1/notify`, async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json({ id: 's1', notify: 'needs' })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', notify: 'all' } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useSessionNotify(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', level: 'needs' })
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0].notify).toBe('needs')
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ level: 'needs' }])
})

it('marks a session read automatically, on its daemon and in the list at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.put(`${DAEMON_URL}/v1/sessions/s1/auto-read`, async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json({ id: 's1', auto_read: true, unread: false })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', auto_read: false, unread: true } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useSessionAutoRead(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', autoRead: true })
  const listed = queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0]
  expect(listed?.auto_read).toBe(true)
  expect(listed?.unread).toBe(false) // its finished turns no longer count
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ auto_read: true }])
})
