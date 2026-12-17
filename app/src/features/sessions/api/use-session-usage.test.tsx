import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import { ApiError } from '@/lib/api/client'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { usageProblem, useSessionUsage } from './use-session-usage'

const wrap = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }

it('asks for the days in the zone given, and takes a 404 as the answer, not tried again', async () => {
  const daemon = addDaemon()
  const asked: string[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/usage`, ({ request }) => {
      asked.push(new URL(request.url).searchParams.get('tz') ?? '')
      return HttpResponse.json({ detail: 'no usage reader' }, { status: 404 })
    }),
  )
  const { result } = renderHook(() => useSessionUsage(daemon.id, 's1', 'Europe/Berlin'), { wrapper: wrap(new QueryClient()) })
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect(asked).toEqual(['Europe/Berlin'])
  expect(usageProblem(result.current.error)).toBe('none')
})

it('tells a computer away from another failure', () => {
  expect(usageProblem(new ApiError(409, 'offline'))).toBe('offline')
  expect(usageProblem(new ApiError(500, 'boom'))).toBe('error')
  expect(usageProblem(new Error('network'))).toBe('error')
})
