import { act, renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import { funnelPath, lanPath, TAILNET_URL } from '@/fixtures/connection'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useConnection, useFunnelOff } from './use-connection'

const PATH = `${DAEMON_URL}/v1/connection`

it('reads the path; a daemon from before it is null, not an error', async () => {
  const daemon = addDaemon()
  server.use(http.get(PATH, () => HttpResponse.json(lanPath())))
  const now = renderHook(() => useConnection(daemon), { wrapper: wrapper() })
  await waitFor(() => expect(now.result.current.data?.kind).toBe('lan'))
  server.use(http.get(PATH, () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 })))
  const older = renderHook(() => useConnection(daemon), { wrapper: wrapper() })
  await waitFor(() => expect(older.result.current.data).toBeNull())
})

it('asks nothing of a daemon this device is not paired with', () => {
  const daemon = addDaemon(null)
  const { result } = renderHook(() => useConnection(daemon), { wrapper: wrapper() })
  expect(result.current.fetchStatus).toBe('idle')
})

it('sends the address it was shown to turn Funnel off, then reads the path again', async () => {
  const daemon = addDaemon()
  const sent: unknown[] = []
  let reads = 0
  server.use(
    http.get(PATH, () => {
      reads++
      return HttpResponse.json(funnelPath())
    }),
    http.post(`${PATH}/funnel/off`, async ({ request }) => {
      sent.push(await request.json())
      return new HttpResponse(null, { status: 202 })
    }),
  )
  const { result } = renderHook(() => ({ path: useConnection(daemon), off: useFunnelOff(daemon) }), { wrapper: wrapper() })
  await waitFor(() => expect(result.current.path.data).toBeTruthy())
  act(() => result.current.off.mutate(TAILNET_URL))
  await waitFor(() => expect(reads).toBe(2))
  expect(sent).toEqual([{ url: TAILNET_URL }])
})
