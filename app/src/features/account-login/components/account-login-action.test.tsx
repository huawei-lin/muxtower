import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import type { components } from '@/lib/api/schema'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useAccountStatuses } from '../api/use-account-login'
import { AccountLoginAction } from './account-login-action'

const node = 'build-box'
const endpoint = `${DAEMON_URL}/v1/accounts/codex/work/login`
const signInUrl = 'https://example.com/sign-in'
const code = 'example-code'

it('loads the node account, sends the code, and refreshes status after closing the terminal', async () => {
  const { id } = addDaemon()
  let sent: unknown
  let statusReads = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/accounts`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('node')).toBe(node)
      statusReads++
      return HttpResponse.json<components['schemas']['AccountLoginInfo'][]>([
        { id: 'work', runtime: 'codex', label: 'Work', status: sent ? 'present' : 'missing' },
      ])
    }),
    http.post(endpoint, ({ request }) => {
      expect(new URL(request.url).searchParams.get('node')).toBe(node)
      return HttpResponse.json<components['schemas']['LoginAttempt']>({ id: 'attempt' })
    }),
    http.get(`${endpoint}/attempt`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('node')).toBe(node)
      return HttpResponse.json<components['schemas']['LoginScreen']>({
        timed_out: false,
        ...(sent ? { status: 'present' } : { screen: `Open this link:\n${signInUrl}` }),
      })
    }),
    http.post(`${endpoint}/attempt/input`, async ({ request }) => {
      expect(new URL(request.url).searchParams.get('node')).toBe(node)
      sent = await request.json()
      return new HttpResponse(null, { status: 204 })
    }),
  )

  const outerSubmit = vi.fn()
  function Account() {
    const status = useAccountStatuses(id, node, true).data?.[0]?.status
    return (
      <form onSubmit={outerSubmit}>
        <p>{status}</p>
        <AccountLoginAction target={{ daemonId: id, node, runtime: 'codex', account: 'work' }} available={status === 'missing'} />
      </form>
    )
  }

  render(<Account />, { wrapper: wrapper() })
  fireEvent.click(await screen.findByRole('button', { name: 'Log in' }))
  expect(await screen.findByRole('dialog', { name: 'Log in to work' })).toBeInTheDocument()
  expect(await screen.findByRole('link', { name: signInUrl })).toHaveAttribute('href', signInUrl)
  const writeText = vi.fn(async () => {})
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  fireEvent.click(screen.getByRole('button', { name: 'Copy the sign-in link' }))
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(signInUrl))
  expect(outerSubmit).not.toHaveBeenCalled()
  const field = screen.getByLabelText('Login code')
  expect(field).toHaveAttribute('type', 'password')
  fireEvent.change(field, { target: { value: code } })
  fireEvent.submit(field.closest('form')!)
  expect(field).toHaveValue('')
  expect(outerSubmit).not.toHaveBeenCalled()

  expect(await screen.findByText('Login is ready.', {}, { timeout: 4_000 })).toBeInTheDocument()
  expect(sent).toEqual({ text: code })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(await screen.findByText('present')).toBeInTheDocument()
  expect(statusReads).toBeGreaterThan(1)
})

it('closes the terminal and reports a failed login check', async () => {
  const { id } = addDaemon()
  server.use(
    http.post(endpoint, () => HttpResponse.json({ id: 'attempt' })),
    http.get(`${endpoint}/attempt`, () => HttpResponse.json({ status: 'expired' })),
  )
  render(<AccountLoginAction target={{ daemonId: id, runtime: 'codex', account: 'work' }} />, { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: 'Log in' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Login did not succeed. The login is expired.')
  expect(screen.queryByRole('dialog')).toBeNull()
})
