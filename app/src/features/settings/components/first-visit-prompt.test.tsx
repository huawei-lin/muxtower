import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import type { SettingView } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { FirstVisitPrompt, useVisit } from './first-visit-prompt'

const push = vi.hoisted(() => ({ support: 'ok', subscribed: false, subscribe: vi.fn(async () => undefined) }))
vi.mock('@/features/push/api/use-push', () => ({
  pushSupport: () => push.support,
  anySubscribed: async () => push.subscribed,
  subscribe: push.subscribe,
}))

const OFFER = {
  key: 'concierge.enabled', label: 'Concierge', kind: 'bool', value: false, offer: true, section: 'Concierge', choices: [],
  help: 'One assistant you talk to instead of each session.', applies: 'now', default: false, source: 'app', pending: false,
} as unknown as SettingView // prettier-ignore

let patched: unknown[]
function hub(offer: boolean) {
  patched = []
  server.use(
    http.get(`${DAEMON_URL}/v1/settings`, () => HttpResponse.json({ machine: 'hub', settings: [{ ...OFFER, offer }] })),
    http.patch(`${DAEMON_URL}/v1/settings`, async ({ request }) => {
      patched.push(((await request.json()) as { values: unknown }).values)
      return HttpResponse.json({ machine: 'hub', settings: [{ ...OFFER, offer: false }] })
    }),
  )
  return addDaemon()
}

/** A new visit: the app started again (the visit's choice is in memory only). */
const visit = () => {
  useVisit.setState({ slot: undefined, done: false })
  return render(<FirstVisitPrompt />, { wrapper: wrapper() })
}

beforeEach(() => {
  push.support = 'ok'
  push.subscribed = false
  push.subscribe.mockClear()
  useDaemonsStore.setState({ pushPrompted: false })
})

it('push first, alone; either answer asks no more; the offer comes on the next visit, and Not now sends false', async () => {
  const daemon = hub(true)
  const first = visit()
  expect(await screen.findByText('Get notified on this device')).toBeInTheDocument()
  expect(screen.queryByText('Concierge:')).toBeNull() // never two at once
  fireEvent.click(screen.getByRole('button', { name: 'Turn on' }))
  await waitFor(() => expect(push.subscribe).toHaveBeenCalledWith(expect.anything(), daemon.id))
  await waitFor(() => expect(screen.queryByText('Get notified on this device')).toBeNull())
  expect(useDaemonsStore.getState().pushPrompted).toBe(true)
  first.unmount()

  visit() // the next visit: the offer, as "label: help", the help's first letter lowered
  expect(await screen.findByText('Concierge:')).toBeInTheDocument()
  expect(screen.getByText(/one assistant you talk to instead of each session\./)).toBeInTheDocument()
  expect(screen.queryByText('Get notified on this device')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
  await waitFor(() => expect(patched).toEqual([{ 'concierge.enabled': false }]))
  await waitFor(() => expect(screen.queryByText('Concierge:')).toBeNull())
})

it('no push prompt where push cannot work or is on already: the offer on this visit', async () => {
  hub(true)
  push.support = 'unsupported'
  const one = visit()
  expect(await screen.findByText('Concierge:')).toBeInTheDocument()
  one.unmount()
  push.support = 'ok'
  push.subscribed = true
  visit()
  expect(await screen.findByText('Concierge:')).toBeInTheDocument()
  expect(useDaemonsStore.getState().pushPrompted).toBe(false)
})

it('Not now to push: nothing more this visit; nothing offered: nothing shown', async () => {
  hub(false)
  visit()
  fireEvent.click(await screen.findByRole('button', { name: 'Not now' }))
  expect(useDaemonsStore.getState().pushPrompted).toBe(true)
  expect(push.subscribe).not.toHaveBeenCalled()
  await waitFor(() => expect(screen.queryByRole('status')).toBeNull())
  const { container } = visit()
  await act(async () => {})
  await waitFor(() => expect(useVisit.getState().slot).toEqual({ kind: 'none' }))
  expect(container).toBeEmptyDOMElement()
})
