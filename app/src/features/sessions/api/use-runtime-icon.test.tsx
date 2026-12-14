import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useRuntimeIcon } from './use-runtime-icon'

it('fetches a mark with the token as a blob: URL, and asks for nothing without one', async () => {
  URL.createObjectURL = vi.fn(() => 'blob:http://app.example/m')
  const daemon = addDaemon()
  const auth: (string | null)[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/runtimes/icons/m1`, ({ request }) => {
      auth.push(request.headers.get('Authorization'))
      return new HttpResponse('<svg xmlns="http://www.w3.org/2000/svg"/>', { headers: { 'Content-Type': 'image/svg+xml' } })
    }),
  )
  const { result } = renderHook(() => useRuntimeIcon(daemon.id, 'm1'), { wrapper: wrapper() })
  await waitFor(() => expect(result.current.data).toBe('blob:http://app.example/m'))
  expect(auth).toEqual(['Bearer good'])
  const none = renderHook(() => useRuntimeIcon(daemon.id, null), { wrapper: wrapper() })
  expect(none.result.current.fetchStatus).toBe('idle')
})
