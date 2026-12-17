import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import { ApiError } from '@/lib/api/client'
import { useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { fetchDaemonMe, useDaemonMe, useExpiredLogins } from './use-daemon-me'

it('sends the bearer token and returns the token name', async () => {
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, ({ request }) =>
      request.headers.get('authorization') === 'Bearer good'
        ? HttpResponse.json({ token_name: 'phone', daemon_name: 'box' })
        : HttpResponse.json({ detail: 'missing or invalid bearer token' }, { status: 401, headers: { 'X-Muxtower-Auth': 'x' } }),
    ),
  )
  const { id } = addDaemon('good')
  const { result } = renderHook(() => useDaemonMe(id), { wrapper: wrapper() })
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(result.current.data?.token_name).toBe('phone')
})

it('surfaces a rejected token as a 401 ApiError', async () => {
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ detail: 'nope' }, { status: 401, headers: { 'X-Muxtower-Auth': 'x' } })),
  )
  const { id } = addDaemon('bad')
  const { result } = renderHook(() => useDaemonMe(id), { wrapper: wrapper() })
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect((result.current.error as ApiError).status).toBe(401)
})

it('does not call an unpaired daemon at all', () => {
  const { id } = addDaemon(null)
  const { result } = renderHook(() => useDaemonMe(id), { wrapper: wrapper() })
  expect(result.current.fetchStatus).toBe('idle')
})

it('names the daemons whose Claude login expired', async () => {
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ token_name: 'phone', daemon_name: 'box', claude_login_expired: true })),
  )
  const { id } = addDaemon('good')
  const { result } = renderHook(() => useExpiredLogins(), { wrapper: wrapper() })
  await waitFor(() => expect(result.current.map((d) => d.id)).toEqual([id]))
})

it('syncs the stored daemon name when /v1/me reports a renamed server', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ token_name: 'phone', daemon_name: 'renamed-host' })))
  const { id } = addDaemon('good')
  useDaemonsStore.getState().update(id, { followName: true })
  const { result } = renderHook(() => useDaemonMe(id), { wrapper: wrapper() })
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(useDaemonsStore.getState().daemons.find((d) => d.id === id)?.name).toBe('renamed-host')
})

const state = useDaemonsStore.getState
const report = (daemon_name: string) => HttpResponse.json({ token_name: 'phone', daemon_name })

it('only adopts a matching legacy label and preserves explicit, preset and fallback labels', async () => {
  let name = 'box'
  server.use(http.get(`${DAEMON_URL}/v1/me`, () => report(name)))
  for (const patch of [{}, { followName: false }, { preset: true }, { via: 'hub' }]) {
    const { id } = addDaemon()
    state().update(id, patch)
    const poll = () => fetchDaemonMe(state().daemons[0], new AbortController().signal)
    name = 'different'
    await poll()
    expect(state().daemons[0].name).toBe('box')
    name = 'box'
    await poll()
    name = 'renamed'
    await poll()
    expect(state().daemons[0].name).toBe(Object.keys(patch).length ? 'box' : 'renamed')
  }
})

it.each(['pair', 'remove', 'reject', 'url', 'newer', 'abort'])('ignores a late name after %s', async (change) => {
  const { id } = addDaemon()
  state().update(id, { followName: true })
  const daemon = state().daemons[0]
  let start!: () => void
  let finish!: () => void
  const started = new Promise<void>((resolve) => {
    start = resolve
  })
  const done = new Promise<void>((resolve) => {
    finish = resolve
  })
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, async () => {
      start()
      await done
      return report('earlier')
    }),
  )
  const controller = new AbortController()
  const request = fetchDaemonMe(daemon, controller.signal).catch((error) => {
    if (!controller.signal.aborted) throw error
  })
  await started
  if (change === 'pair') state().add({ ...daemon, token: 'fresh', name: 'replacement' })
  if (change === 'remove') state().remove(id)
  if (change === 'reject') state().update(id, { rejected: true })
  if (change === 'url') state().update(id, { url: 'https://new.example' })
  if (change === 'abort') controller.abort()
  if (change === 'newer') {
    server.use(http.get(`${DAEMON_URL}/v1/me`, () => report('newer')))
    await fetchDaemonMe(daemon, controller.signal)
    expect(state().daemons[0].name).toBe('newer')
  }
  const before = state().daemons
  finish()
  await request
  expect(state().daemons).toBe(before)
})
