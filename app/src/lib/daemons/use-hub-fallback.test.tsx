import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, expect, it } from 'vitest'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useFallback } from './fallback'
import { useDaemonsStore } from './store'
import { useHubFallback } from './use-hub-fallback'

afterEach(() => useFallback.setState({ down: {} }))

it('a hub taken for down that rejects this device token is asked no more', async () => {
  let asked = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => {
      asked += 1
      return HttpResponse.json({ detail: 'nope' }, { status: 401, headers: { 'X-Muxtower-Auth': 'invalid-credentials' } })
    }),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json({ detail: 'nope' }, { status: 401 })),
  )
  const hub = addDaemon('revoked')
  useDaemonsStore.getState().setDirect(hub.id, [{ node: 'build-box', url: 'https://build-box.example', token: 'direct' }])
  useFallback.getState().setDown(hub.id, true)
  const { unmount } = renderHook(() => useHubFallback())
  await waitFor(() => expect(useDaemonsStore.getState().daemons.find((d) => d.id === hub.id)?.rejected).toBe(true))
  expect(hub.id in useFallback.getState().down).toBe(false)
  unmount()
  expect(asked).toBe(1)
})
