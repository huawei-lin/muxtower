import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { POLL_MS, requestAnswerOptions } from '../api/use-waiting-request'
import { heldRequest } from '../model/held-request'
import { WaitingPage } from './waiting-page'

// Made-up request: what the daemon answers `POST /v1/pair/requests`.
const made = (n = 1) => ({
  id: `req-${n}`,
  approve_secret: `approve-secret-${n}-xxxxxxxxxxxxxxxx`,
  waiter_key: `waiter-key-${n}-xxxxxxxxxxxxxxxxxxxx`,
  short_code: n === 1 ? 'K7QM-3XRP' : 'M4VS-9HQD',
  match_code: n === 1 ? '4827' : '3196',
  expires_at: new Date(Date.now() + 300_000).toISOString(),
})
const status = (state: 'pending' | 'allowed' | 'denied', targets: unknown = null) =>
  HttpResponse.json({
    state,
    expires_at: new Date(Date.now() + 300_000).toISOString(),
    match_code: '4827',
    device_name: 'Car Chrome',
    targets,
  })

beforeEach(() => sessionStorage.clear())
afterEach(() => sessionStorage.clear())

function show() {
  const daemon = addDaemon(null)
  render(<WaitingPage daemon={daemon} fallback={<p>pair with a code</p>} />, { wrapper: wrapper() })
  return daemon
}

it('asks once, shows the short code first, the match code and a QR of the fragment link; the waiter key in no URL', async () => {
  const asked: unknown[] = []
  const polled: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, async ({ request }) => {
      asked.push(await request.json())
      return HttpResponse.json(made(), { status: 201 })
    }),
    http.post(`${DAEMON_URL}/v1/pair/requests/status`, async ({ request }) => {
      polled.push([new URL(request.url).search, await request.json()])
      return status('pending')
    }),
  )
  show()
  expect(await screen.findByLabelText('Short code K7QM-3XRP')).toHaveTextContent('K7QM-3XRP')
  expect(screen.getByLabelText('Match code 4827')).toBeVisible()
  expect(screen.getByRole('img', { name: /QR code/ })).toBeInTheDocument()
  await waitFor(() => expect(polled.length).toBeGreaterThan(0))
  expect(asked).toEqual([{ device_name: expect.any(String) }])
  expect(polled[0]).toEqual(['', { id: 'req-1', waiter_key: made().waiter_key }])
  expect(location.href).not.toContain('waiter')
  // Kept for this tab, so a reload shows the same code.
  expect(heldRequest(DAEMON_URL)?.id).toBe('req-1')
})

it('a reload of the tab shows the request it holds instead of making another', async () => {
  let creates = 0
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, () => {
      creates += 1
      return HttpResponse.json(made(creates), { status: 201 })
    }),
    http.post(`${DAEMON_URL}/v1/pair/requests/status`, () => status('pending')),
  )
  sessionStorage.setItem(
    `muxtower.pair-request:${DAEMON_URL}`,
    JSON.stringify({ ...made(7), short_code: 'TQ9R-5MZC', deviceName: 'Car Chrome' }),
  )
  show()
  expect(await screen.findByLabelText('Short code TQ9R-5MZC')).toBeVisible()
  expect(creates).toBe(0)
})

it('polls every 2 s while pending, and stops once answered or gone', () => {
  const daemon = { id: 'd', name: 'box', url: DAEMON_URL, token: null }
  const every = requestAnswerOptions(daemon, { ...made(), deviceName: 'x' }).refetchInterval as (q: unknown) => number | false
  expect(POLL_MS).toBe(2000)
  expect(every({ state: { data: undefined, error: null } })).toBe(2000)
  expect(every({ state: { data: { state: 'pending' }, error: null } })).toBe(2000)
  expect(every({ state: { data: { state: 'denied' }, error: null } })).toBe(false)
  expect(every({ state: { data: undefined, error: new Error('gone') } })).toBe(false)
})

it('allowed: claims each code at its daemon (the own one at the address it opened) and is paired', async () => {
  const claims: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, () => HttpResponse.json(made(), { status: 201 })),
    http.post(`${DAEMON_URL}/v1/pair/requests/status`, () =>
      status('allowed', [
        { url: null, name: 'build-box', code: 'OWN-CODE' },
        { url: 'https://lab-pi.example', name: 'lab-pi', code: 'LAB-CODE' },
      ]),
    ),
    http.post(`${DAEMON_URL}/v1/pair/claim`, async ({ request }) => {
      claims.push(['own', await request.json()])
      return HttpResponse.json({ token: 'tok-own', daemon_name: 'build-box', device_name: 'Car Chrome' })
    }),
    http.post('https://lab-pi.example/v1/pair/claim', async ({ request }) => {
      claims.push(['lab', await request.json()])
      return HttpResponse.json({ token: 'tok-lab', daemon_name: 'lab-pi', device_name: 'Car Chrome' })
    }),
  )
  show()
  await waitFor(() => expect(useDaemonsStore.getState().daemons.filter((d) => d.token).length).toBe(2))
  expect(claims).toEqual(
    expect.arrayContaining([
      ['own', { code: 'OWN-CODE', device_name: 'Car Chrome' }],
      ['lab', { code: 'LAB-CODE', device_name: 'Car Chrome' }],
    ]),
  )
  expect(useDaemonsStore.getState().daemons.find((d) => d.url === DAEMON_URL)?.token).toBe('tok-own')
  expect(heldRequest(DAEMON_URL)).toBeNull()
})

it('denied: says so and offers a new code, which makes a new request', async () => {
  let creates = 0
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, () => {
      creates += 1
      return HttpResponse.json(made(creates), { status: 201 })
    }),
    http.post(`${DAEMON_URL}/v1/pair/requests/status`, ({ request }) =>
      request.json().then((body) => ((body as { id: string }).id === 'req-1' ? status('denied') : status('pending'))),
    ),
  )
  show()
  expect(await screen.findByText('The phone said no')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: /Show a new code/ }))
  expect(await screen.findByLabelText('Short code M4VS-9HQD')).toBeVisible()
  expect(creates).toBe(2)
})

it('expired (404 on poll): offers a new code', async () => {
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, () => HttpResponse.json(made(), { status: 201 })),
    http.post(`${DAEMON_URL}/v1/pair/requests/status`, () => HttpResponse.json({ detail: 'expired' }, { status: 404 })),
  )
  show()
  expect(await screen.findByText('This code expired')).toBeVisible()
  expect(screen.getByRole('button', { name: /Show a new code/ })).toBeVisible()
  expect(heldRequest(DAEMON_URL)).toBeNull()
})

it('409 (no paired device here, or requests off): the pairing code form instead', async () => {
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, () =>
      HttpResponse.json(
        { detail: 'no device is paired here to allow a request: pair the first one with `muxtower pair`' },
        { status: 409 },
      ),
    ),
  )
  show()
  expect(await screen.findByText('pair with a code')).toBeVisible()
})

it.each([404, 405])('%i (a daemon from before pairing by request): the pairing code form at once', async (code) => {
  let creates = 0
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, () => {
      creates += 1
      return HttpResponse.json({ detail: 'Not Found' }, { status: code })
    }),
  )
  show()
  expect(await screen.findByText('pair with a code')).toBeVisible()
  expect(creates).toBe(1)
})

it('429: says when it asks again (Retry-After), then asks again', async () => {
  let creates = 0
  server.use(
    http.post(`${DAEMON_URL}/v1/pair/requests`, () => {
      creates += 1
      return creates === 1
        ? HttpResponse.json({ detail: 'too many' }, { status: 429, headers: { 'Retry-After': '1' } })
        : HttpResponse.json(made(), { status: 201 })
    }),
    http.post(`${DAEMON_URL}/v1/pair/requests/status`, () => status('pending')),
  )
  show()
  expect(await screen.findByText(/Asking again in 1 s/)).toBeVisible()
  expect(await screen.findByLabelText('Short code K7QM-3XRP', undefined, { timeout: 4000 })).toBeVisible()
  expect(creates).toBe(2)
})
