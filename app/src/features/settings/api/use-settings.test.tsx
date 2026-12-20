import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { daemonKey } from '@/lib/query'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useChangeSettings } from './use-settings'

it('invalidates runtimes and nodes queries when launch.mode changes', async () => {
  server.use(
    http.patch(`${DAEMON_URL}/v1/settings`, () =>
      HttpResponse.json({
        machine: 'hub',
        settings: [],
        layout: { categories: [], groups: [] },
      }),
    ),
  )
  const { id } = addDaemon()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  const Wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>

  const { result } = renderHook(() => useChangeSettings(id), { wrapper: Wrapper })
  result.current.mutate({ 'launch.mode': { codex: 'full-auto' } })

  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  const keys = invalidate.mock.calls.map((c) => c[0]?.queryKey)
  expect(keys).toContainEqual(daemonKey(id, 'runtimes'))
  expect(keys).toContainEqual(daemonKey(id, 'nodes'))
})
