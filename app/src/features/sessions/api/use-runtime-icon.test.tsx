import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ICON_AGAIN_MS, inspectSvg, isColoredSvg, useRuntimeIcon } from './use-runtime-icon'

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
  await waitFor(() => expect(result.current.data).toEqual({ url: 'blob:http://app.example/m', colored: false, currentColorOnly: false }))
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
  await waitFor(() => expect(result.current.data).toEqual({ url: 'blob:http://app.example/n', colored: false, currentColorOnly: false }))
})

it('distinguishes monochrome shapes from brand-coloured, gradient, and multi-tone SVGs', () => {
  // Monochrome shapes stay masked so they follow the light and dark themes.
  expect(isColoredSvg('<svg xmlns="http://www.w3.org/2000/svg" fill="none" stroke="currentColor"><path d="M0 0h1"/></svg>')).toBe(false)
  expect(isColoredSvg('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h1"/></svg>')).toBe(false)
  expect(isColoredSvg('<svg xmlns="http://www.w3.org/2000/svg"><path fill="#000" stroke="black" d="M0 0h1"/></svg>')).toBe(false)
  expect(
    isColoredSvg(
      '<svg xmlns="http://www.w3.org/2000/svg"><mask id="m"><rect fill="#fff" width="24" height="24"/></mask><path mask="url(#m)" fill="#000" d="M0 0h1"/></svg>',
    ),
  ).toBe(false)
  expect(isColoredSvg('not xml')).toBe(false)

  // Brand-coloured, gradient, and multi-tone SVGs keep their own colours.
  expect(isColoredSvg('<svg xmlns="http://www.w3.org/2000/svg"><path fill="#D97757" d="M0 0h1"/></svg>')).toBe(true)
  expect(isColoredSvg('<svg xmlns="http://www.w3.org/2000/svg"><path style="fill: rgb(49, 134, 255)" d="M0 0h1"/></svg>')).toBe(true)
  expect(
    isColoredSvg(
      '<svg xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g"><stop stop-color="#B1A7FF"/><stop offset="1" stop-color="#3941FF"/></linearGradient></defs><path fill="url(#g)" d="M0 0h1"/></svg>',
    ),
  ).toBe(true)
  expect(
    isColoredSvg(
      '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="#111111" width="24" height="24"/><path fill="#ffffff" d="M4 4h16v16H4z"/></svg>',
    ),
  ).toBe(true)
  expect(
    inspectSvg('<svg xmlns="http://www.w3.org/2000/svg" fill="currentColor" viewBox="0 0 24 24"><path d="M0 0h24v24H0z"/></svg>'),
  ).toEqual({ colored: false, currentColorOnly: true })
})
