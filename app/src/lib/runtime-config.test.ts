import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { useDaemonsStore } from './daemons/store'
import { resolveBundledOrigin, useConfiguredDaemons, usePairDestination } from './runtime-config'

const entry = { name: 'Build box', url: 'http://box.example' }
const origin = 'https://box.example'

it('uses the browser origin only for an explicitly inferred, single, credential-free bundled daemon', () => {
  const inferred = { bundled_origin: true, daemons: [entry] }
  expect(resolveBundledOrigin(inferred, origin).daemons?.[0].url).toBe(origin)
  expect(resolveBundledOrigin(inferred, 'http://localhost:8741').daemons?.[0].url).toBe('http://localhost:8741')
  const prefixed = { bundled_origin: true, daemons: [{ ...entry, url: 'http://box.example/tools/hub/' }] }
  expect(resolveBundledOrigin(prefixed, origin).daemons?.[0].url).toBe('https://box.example/tools/hub')
  expect(resolveBundledOrigin(inferred, 'null')).toBe(inferred)
  for (const config of [
    {},
    { daemons: [entry] },
    { ...inferred, daemons: [{ ...entry, url: 'bad address' }] },
    { ...inferred, daemons: [entry, entry] },
    ...[false, true].map((acknowledge_public_tokens) => ({
      ...inferred,
      acknowledge_public_tokens,
      daemons: [{ ...entry, token: 'sample' }],
    })),
  ]) {
    expect(resolveBundledOrigin(config, origin)).toBe(config)
  }
})

it('prioritizes a current HTTPS target over a stale HTTP entry without editing the stored record', async () => {
  const old = useDaemonsStore.getState().add({ ...entry, token: null })
  server.use(http.get('*/config.json', () => HttpResponse.json({ daemons: [{ ...entry, url: origin }] })))
  const { result } = renderHook(
    () => {
      useConfiguredDaemons()
      return usePairDestination()
    },
    { wrapper: wrapper() },
  )
  await waitFor(() => expect(result.current.target?.url).toBe(origin))
  expect(useDaemonsStore.getState().daemons).toContainEqual(old)
  useDaemonsStore.setState({ daemons: [] })
})
