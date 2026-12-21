import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { PairClaim } from './pair-claim'
import { PairCodeForm } from './pair-code-form'
import { AddDaemonDialog } from './add-daemon-dialog'

const button = (name: string) => screen.getByRole('button', { name })
const fill = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const ok = () => HttpResponse.json({ device_name: 'Phone', token: 'sample-token', daemon_name: 'Box' })

it('submits the exact HTTPS URL and device name and never echoes a server error containing the code', async () => {
  const seen: unknown[] = []
  server.use(
    http.post('https://box.example/v1/pair/claim', async ({ request }) => {
      seen.push([request.redirect, await request.json()])
      return HttpResponse.json({ detail: 'echo TEST-CODE' }, { status: 401, headers: { 'x-muxtower-auth': '1' } })
    }),
  )
  render(<AddDaemonDialog open initialUrl="https://box.example" onOpenChange={vi.fn()} />, { wrapper: wrapper() })
  expect(screen.getByLabelText('Daemon URL')).toHaveValue('https://box.example')
  fill('Daemon URL', 'https://box.example/pair#c=TEST-CODE')
  expect(screen.getByLabelText('Daemon URL')).toHaveValue('')
  expect(screen.getByLabelText('Pairing code')).toBeDisabled()
  fill('Daemon URL', 'https://box.example')
  fill('Pairing code', 'TEST-CODE')
  fireEvent.click(button('Continue'))
  fill('Name this device', 'Phone')
  fireEvent.click(button('Pair'))
  expect(await screen.findByText(/Code incorrect/)).toBeVisible()
  expect(seen).toEqual([['error', { code: 'TEST-CODE', device_name: 'Phone' }]])
  expect(document.body.textContent).not.toContain('TEST-CODE')
  fireEvent.click(button('Edit address or code'))
  expect(screen.getByLabelText('Pairing code')).toHaveValue('')
  fill('Pairing code', 'NEW-CODE')
  fill('Daemon URL', 'https://different.example')
  expect(screen.getByLabelText('Pairing code')).toHaveValue('')
})

it('keeps successes across retries, including a malformed sibling, and only submits a corrected code on confirmation', async () => {
  const seen: string[] = []
  server.use(
    http.post('https://one.example/v1/pair/claim', () => {
      seen.push('one')
      return ok()
    }),
    http.post('https://two.example/v1/pair/claim', () => {
      seen.push('two')
      return seen.length === 2 ? HttpResponse.error() : ok()
    }),
    http.post('https://three.example/v1/pair/claim', () => {
      seen.push('three')
      return ok()
    }),
  )
  const done = vi.fn()
  render(
    <PairClaim
      targets={[
        { url: 'https://one.example', code: 'FIRST', name: 'Office' },
        { url: 'https://user:secret@invalid.example', code: 'SECOND' },
        { url: 'https://two.example', code: 'THIRD' },
      ]}
      onDone={done}
    />,
    { wrapper: wrapper() },
  )
  expect(document.body.textContent).not.toContain('secret')
  fireEvent.click(button('Pair 2 daemons'))
  expect(await screen.findByText(/Cannot reach/)).toBeVisible()
  fireEvent.click(button('Retry'))
  await waitFor(() => expect(screen.getAllByText('Paired')).toHaveLength(2))
  fireEvent.click(button('Edit address or code'))
  fill('Daemon URL', 'https://three.example')
  fill('Pairing code', 'NEW-CODE')
  fireEvent.click(button('Continue'))
  expect(seen).toEqual(['one', 'two', 'two'])
  fireEvent.click(button('Pair'))
  await waitFor(() => expect(screen.getAllByText('Paired')).toHaveLength(3))
  expect(seen).toEqual(['one', 'two', 'two', 'three'])
  fireEvent.click(button('Continue'))
  expect(done).toHaveBeenCalledOnce()
  const paired = useDaemonsStore.getState().daemons
  expect(paired.find((d) => d.url === 'https://one.example')).toMatchObject({ name: 'Office', followName: false })
  expect(paired.find((d) => d.url === 'https://two.example')).toMatchObject({ name: 'Box', followName: true })
  useDaemonsStore.setState({ daemons: [] })
})

it('allows a failed first visit to edit and try again without a no-op Continue button', async () => {
  server.use(http.post('https://box.example/v1/pair/claim', () => HttpResponse.error()))
  render(<PairCodeForm url="https://box.example" />, { wrapper: wrapper() })
  fill('Pairing code', 'TEST-CODE')
  fireEvent.click(button('Continue'))
  fireEvent.click(button('Pair'))
  expect(await screen.findByText(/Cannot reach/)).toBeVisible()
  expect(screen.queryByText('Continue')).toBeNull()
  fireEvent.click(button('Edit address or code'))
  expect(screen.getByLabelText('Daemon URL')).toHaveValue('https://box.example')
})

it('does not mistake a proxy response for a successful pairing', async () => {
  server.use(http.post('https://box.example/v1/pair/claim', () => HttpResponse.json({ detail: 'TEST-CODE' })))
  render(<PairClaim targets={[{ url: 'https://box.example', code: 'TEST-CODE' }]} onDone={vi.fn()} />, { wrapper: wrapper() })
  fireEvent.click(button('Pair'))
  expect(await screen.findByText(/Unexpected response/)).toBeVisible()
  expect(document.body.textContent).not.toContain('TEST-CODE')
  expect(button('Retry')).toBeEnabled()
})
