import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { ApprovePage } from './approve-page'

// Two daemons this phone paired with itself; the request waits at the second. Made-up names and addresses.
const BUILD = 'https://build-box.example'
const LAB = 'https://lab-pi.example'

const view = (fields: Record<string, unknown> = {}) => ({
  id: 'req-1',
  device_name: 'Car Chrome',
  match_code: '4827',
  source: '192.168.1.42',
  source_kind: 'private',
  caution: null,
  state: 'pending',
  created_at: new Date().toISOString(),
  expires_at: new Date(Date.now() + 240_000).toISOString(),
  ...fields,
})

beforeEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  useDaemonsStore.getState().add({ name: 'build-box', url: BUILD, token: 'tok-build' })
  useDaemonsStore.getState().add({ name: 'lab-pi', url: LAB, token: 'tok-lab' })
})

/** The lab holds the request; the build box holds none. Records every call, with its token. */
function daemons(found = view()) {
  const calls: Array<[string, string, unknown]> = []
  const record =
    (where: string) =>
    async ({ request }: { request: Request }) => {
      calls.push([
        where,
        `${new URL(request.url).pathname} ${request.headers.get('authorization')}`,
        await request.json().catch(() => null),
      ])
    }
  server.use(
    http.post(`${BUILD}/v1/pair/requests/find`, async (r) => {
      await record('build')(r)
      return HttpResponse.json({ detail: 'none' }, { status: 404 })
    }),
    http.post(`${LAB}/v1/pair/requests/find`, async (r) => {
      await record('lab')(r)
      return HttpResponse.json(found)
    }),
    http.post(`${BUILD}/v1/pair/codes`, async (r) => {
      await record('build')(r)
      return HttpResponse.json({ code: 'BUILD-CODE', expires_at: new Date(Date.now() + 300_000).toISOString() })
    }),
    http.post(`${LAB}/v1/pair/requests/allow`, async (r) => {
      await record('lab')(r)
      return HttpResponse.json({ ...found, state: 'allowed' })
    }),
    http.post(`${LAB}/v1/pair/requests/deny`, async (r) => {
      await record('lab')(r)
      return HttpResponse.json({ ...found, state: 'denied' })
    }),
    http.post('https://attacker.example/*', () => {
      calls.push(['qr-address', 'called', null])
      return HttpResponse.json({})
    }),
  )
  return calls
}

const ticket = { id: 'req-1', secret: 'approve-secret-xxxxxxxxxxxxxxxx', askedAt: 'https://attacker.example' }

it('a scanned QR: asks each own daemon with its own token (never the QR address); Allow sends the others’ codes to the host', async () => {
  const calls = daemons()
  const done = vi.fn()
  render(<ApprovePage ticket={ticket} onDone={done} />, { wrapper: wrapper() })
  expect(await screen.findByRole('heading', { name: 'Allow “Car Chrome” to pair?' })).toBeVisible()
  expect(screen.getByLabelText('Match code 4827')).toBeVisible()
  expect(screen.getByText('From your network')).toBeVisible()
  expect(screen.getByText('holds this request')).toBeVisible()
  expect(calls).toEqual(
    expect.arrayContaining([
      ['build', '/v1/pair/requests/find Bearer tok-build', { id: 'req-1', approve_secret: ticket.secret }],
      ['lab', '/v1/pair/requests/find Bearer tok-lab', { id: 'req-1', approve_secret: ticket.secret }],
    ]),
  )
  fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
  expect(await screen.findByRole('heading', { name: 'Allowed' })).toBeVisible()
  expect(calls.slice(2)).toEqual([
    ['build', '/v1/pair/codes Bearer tok-build', null],
    ['lab', '/v1/pair/requests/allow Bearer tok-lab', { id: 'req-1', targets: [{ url: BUILD, name: 'build-box', code: 'BUILD-CODE' }] }],
  ])
  expect(calls.some(([where]) => where === 'qr-address')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Done' }))
  expect(done).toHaveBeenCalled()
})

it('a daemon that gives no code for now is left out and named with its wait; the others are still allowed', async () => {
  daemons()
  server.use(
    http.post(`${BUILD}/v1/pair/codes`, () => HttpResponse.json({ detail: 'too many' }, { status: 429, headers: { 'Retry-After': '43' } })),
  )
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: wrapper() })
  fireEvent.click(await screen.findByRole('button', { name: 'Allow' }))
  expect(await screen.findByRole('heading', { name: 'Allowed' })).toBeVisible()
  expect(screen.getByText(/build-box \(too many pairing codes asked for; try again in 43 s\) gave no code/)).toBeVisible()
})

it('Deny tells the host and nothing is paired', async () => {
  const calls = daemons()
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: wrapper() })
  fireEvent.click(await screen.findByRole('button', { name: 'Deny' }))
  expect(await screen.findByRole('heading', { name: 'Denied' })).toBeVisible()
  expect(calls.at(-1)).toEqual(['lab', '/v1/pair/requests/deny Bearer tok-lab', { id: 'req-1' }])
  expect(calls.some(([, call]) => call.startsWith('/v1/pair/codes'))).toBe(false)
})

it('from the internet: the digits are hidden and typed; Allow waits until they match', async () => {
  daemons(view({ source_kind: 'internet', source: '203.0.113.57', caution: 'This device is on the internet, not on your network.' }))
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: wrapper() })
  expect(await screen.findByText('This device is on the internet, not on your network.')).toBeVisible()
  expect(screen.queryByLabelText('Match code 4827')).toBeNull()
  expect(document.body.textContent).not.toContain('4827')
  const allow = screen.getByRole('button', { name: 'Allow' })
  const digits = screen.getByLabelText('Type the 4 digits the other screen shows')
  expect(allow).toBeDisabled()
  fireEvent.change(digits, { target: { value: '4828' } })
  expect(allow).toBeDisabled()
  expect(screen.getByText('Not the same digits.')).toBeVisible()
  fireEvent.change(digits, { target: { value: '4827' } })
  expect(allow).toBeEnabled()
})

it.each([
  ['this_machine', 'From the computer muxtower runs on'],
  ['private', 'From your network'],
  ['tailnet', 'From your tailnet'],
  ['internet', 'From the internet'],
])('names a %s source and shows the daemon’s caution words as given', async (kind, label) => {
  daemons(view({ source_kind: kind, caution: kind === 'private' ? null : `Caution words for ${kind}.` }))
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: wrapper() })
  expect(await screen.findByText(label)).toBeVisible()
  if (kind !== 'private') expect(screen.getByText(`Caution words for ${kind}.`)).toBeVisible()
})

it('the device name is untrusted: shown as text, never as markup', async () => {
  const name = '<img src=x onerror="alert(1)">Car'
  daemons(view({ device_name: name }))
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: wrapper() })
  expect(await screen.findByRole('heading', { name: `Allow “${name}” to pair?` })).toBeVisible()
  expect(document.querySelector('img[src="x"]')).toBeNull()
})

it('a typed short code: the dash put in, found across daemons, shown in one line that opens the review', async () => {
  const calls = daemons()
  render(<ApprovePage ticket={null} onDone={vi.fn()} />, { wrapper: wrapper() })
  const field = screen.getByLabelText("The other screen's code")
  fireEvent.change(field, { target: { value: 'm4vs9h' } })
  expect(field).toHaveValue('M4VS-9H')
  expect(screen.getByRole('button', { name: 'Find' })).toBeDisabled()
  fireEvent.change(field, { target: { value: 'M4VS-9HQD' } })
  const line = await screen.findByRole('button', { name: 'Review “Car Chrome”' })
  expect(screen.getByText('Found at lab-pi')).toBeVisible()
  expect(line).toHaveTextContent('192.168.1.42')
  expect(line).toHaveTextContent('4827')
  expect(calls.filter(([, call]) => call.startsWith('/v1/pair/requests/find')).map(([, , body]) => body)).toEqual([
    { short_code: 'M4VS9HQD' },
    { short_code: 'M4VS9HQD' },
  ])
  fireEvent.click(line)
  expect(await screen.findByRole('heading', { name: 'Allow “Car Chrome” to pair?' })).toBeVisible()
})

it('a code no daemon holds: says so', async () => {
  server.use(http.post('*/v1/pair/requests/find', () => HttpResponse.json({ detail: 'none' }, { status: 404 })))
  render(<ApprovePage ticket={null} onDone={vi.fn()} />, { wrapper: wrapper() })
  fireEvent.change(screen.getByLabelText("The other screen's code"), { target: { value: 'ZZZZ-ZZZZ' } })
  expect(await screen.findByText('No request waits with that code')).toBeVisible()
})

it('a daemon that cannot answer is named, when none holds it', async () => {
  server.use(
    http.post(`${BUILD}/v1/pair/requests/find`, () => HttpResponse.json({ detail: 'none' }, { status: 404 })),
    http.post(`${LAB}/v1/pair/requests/find`, () => HttpResponse.json({ detail: 'too many lookups' }, { status: 429 })),
  )
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: wrapper() })
  await waitFor(() => expect(screen.getByText(/lab-pi could not look: too many lookups/)).toBeVisible())
})

/** A query client the test can look into. */
function withClient() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  const Wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const finds = () => client.getQueryCache().findAll({ predicate: (q) => q.queryKey[2] === 'pair-request-find' }).length
  return { client, Wrapper, finds }
}

it.each(['Allow', 'Deny'])('%s: what every daemon answered for that request is forgotten, and no daemon is asked again', async (action) => {
  const calls = daemons()
  const { Wrapper, finds } = withClient()
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: Wrapper })
  await screen.findByRole('heading', { name: 'Allow “Car Chrome” to pair?' })
  expect(finds()).toBe(2)
  fireEvent.click(screen.getByRole('button', { name: action }))
  expect(await screen.findByRole('heading', { name: action === 'Allow' ? 'Allowed' : 'Denied' })).toBeVisible()
  expect(finds()).toBe(0)
  await new Promise((r) => setTimeout(r, 50))
  expect(calls.filter(([, call]) => call.startsWith('/v1/pair/requests/find'))).toHaveLength(2)
  expect(screen.getByRole('heading', { name: action === 'Allow' ? 'Allowed' : 'Denied' })).toBeVisible()
})

it('a QR opened where this phone holds no daemon (another address of the app): says where to scan it instead', () => {
  useDaemonsStore.setState({ daemons: [] })
  render(<ApprovePage ticket={ticket} onDone={vi.fn()} />, { wrapper: wrapper() })
  expect(screen.getByText('This device is not paired here')).toBeVisible()
  expect(
    screen.getByText(/Open muxtower where this phone is paired, then Approve a device › Scan a QR instead, or type the short code/),
  ).toBeVisible()
})

it('Approve a device opened with no daemon and no QR: only a paired device can let another in', () => {
  useDaemonsStore.setState({ daemons: [] })
  render(<ApprovePage ticket={null} onDone={vi.fn()} />, { wrapper: wrapper() })
  expect(screen.getByText('Only a paired device can let another one in.')).toBeVisible()
})
