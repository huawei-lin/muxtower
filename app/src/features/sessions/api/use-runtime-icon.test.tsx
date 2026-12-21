import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ICON_AGAIN_MS, useRuntimeIcon } from './use-runtime-icon'

afterEach(() => vi.useRealTimers())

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

it("asks again for a mark it could not have, so a node's shows once its node says hello again", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'setInterval'] })
  URL.createObjectURL = vi.fn(() => 'blob:http://app.example/n')
  const daemon = addDaemon()
  let known = false
  let asked = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/runtimes/icons/n1`, () => {
      asked += 1
      return known
        ? new HttpResponse('<svg xmlns="http://www.w3.org/2000/svg"/>', { headers: { 'Content-Type': 'image/svg+xml' } })
        : HttpResponse.json({ detail: 'no such mark' }, { status: 404 })
    }),
  )
  const { result } = renderHook(() => useRuntimeIcon(daemon.id, 'n1'), { wrapper: wrapper() })
  await vi.advanceTimersByTimeAsync(2_000) // once, and once more
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect(asked).toBe(2)
  known = true // its node said hello
  await vi.advanceTimersByTimeAsync(ICON_AGAIN_MS)
  await waitFor(() => expect(result.current.data).toBe('blob:http://app.example/n'))
})
