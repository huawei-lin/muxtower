import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { usePlanUsagePrefs } from '@/features/plan-usage/store'
import { claude, fakeHub } from '@/features/plan-usage/test/hub'
import type { MachineSettings, SettingView } from '@/lib/api/types'
import { buildPairLink } from '@/features/pairing/pair-link'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { APP_LAYOUT } from '../model/app-layout'
import { CategoryPage } from './category-page'

const view = (key: string, over: Partial<SettingView>) =>
  ({ key, label: key, help: '', section: 'S', group: '', kind: 'choice', applies: 'now', value: null, default: null,
    source: 'default', pending: false, choices: [], hub_only: false, more: false, hidden: false, switch_off: null, switch_on: null, ...over,
  }) as SettingView // prettier-ignore

const LISTED: MachineSettings = {
  machine: 'build-box',
  layout: APP_LAYOUT,
  settings: [
    view('recovery.mode', { label: 'Interrupted sessions', group: 'sessions.restart', choices: ['ask', 'auto', 'off'], value: 'ask', default: 'ask' }),
    view('summaries.provider', { label: 'Summarize with', group: 'voice.read_aloud', choices: ['off', 'codex'], value: 'codex', source: 'config_file' }),
    view('summaries.min_chars', { label: 'Longer than', group: 'voice.read_aloud', kind: 'number', value: 800, default: 400, source: 'app', applies: 'restart', pending: true }),
    view('plan_usage.enabled', { label: 'Read plan usage', group: 'notifications.plan_usage', kind: 'bool', value: true, default: true, hub_only: true }),
  ],
} // prettier-ignore

function hubWith(enabled = true) {
  const hub = fakeHub({ enabled, accounts: [claude()] })
  server.use(http.get(`${DAEMON_URL}/v1/settings`, () => HttpResponse.json(LISTED)))
  return hub
}

async function open(category: string) {
  const root = createRootRoute({ component: () => <CategoryPage category={category} /> })
  const Wrapper = wrapper()
  await act(async () => {
    render(
      <Wrapper>
        <RouterProvider router={createRouter({ routeTree: root, history: createMemoryHistory() })} />
      </Wrapper>,
    )
  })
}

beforeEach(() => usePlanUsagePrefs.setState({ threshold: 80 }))

it('sends a change as it is made', async () => {
  const hub = hubWith()
  await open('sessions')
  fireEvent.click(await screen.findByRole('radio', { name: 'auto' }))
  await waitFor(() => expect(hub.settings).toEqual([{ 'recovery.mode': 'auto' }]))
})

it("the file's setting is shown locked, a restart is waited for, and ↺ sends null", async () => {
  const hub = hubWith()
  await open('voice')
  expect(await screen.findByText(/Longer than applies when muxtower restarts on build-box/)).toBeInTheDocument()
  const locked = screen.getByText('Set by the config file (summaries.provider)').closest('[data-setting]')!
  expect(within(locked as HTMLElement).getByRole('group')).toBeDisabled()
  expect(within(locked as HTMLElement).queryByRole('button', { name: /Back to the default/ })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Back to the default: Longer than' }))
  await waitFor(() => expect(hub.settings).toEqual([{ 'summaries.min_chars': null }]))
})

it('plan usage turned off for every machine: the hub is sent false', async () => {
  const hub = hubWith()
  await open('notifications')
  fireEvent.click(await screen.findByRole('switch', { name: 'Read plan usage' }))
  await waitFor(() => expect(hub.settings).toEqual([{ 'plan_usage.enabled': false }]))
})

it('plan usage lists every account in its group, open: no row or More to open first', async () => {
  hubWith()
  await open('notifications')
  const account = await screen.findByRole('region', { name: 'Claude' })
  expect(within(account).getByRole('meter', { name: '5-hour session' })).toHaveAttribute('aria-valuenow', '44')
  expect(screen.queryByRole('link', { name: 'Accounts' })).toBeNull()
})

it("this device's threshold: beside the hub's switch, tagged; kept here", async () => {
  hubWith()
  await open('notifications')
  const row = (await screen.findByRole('radiogroup', { name: 'Highlight from' })).closest('[data-setting]') as HTMLElement
  expect(within(row).getByText('this device')).toBeInTheDocument()
  fireEvent.click(within(row).getByRole('radio', { name: '90%' }))
  expect(usePlanUsagePrefs.getState().threshold).toBe(90)
})

it('the threshold is not offered while plan usage is off', async () => {
  hubWith(false)
  await open('notifications')
  await screen.findByRole('switch', { name: 'Read plan usage' })
  expect(screen.queryByRole('radiogroup', { name: /Highlight from/ })).toBeNull()
})

it('keeps failed pairing targets available while the first paired hub loads its settings', async ({ onTestFinished }) => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }))
  onTestFinished(() => {
    vi.unstubAllGlobals()
  })
  useDaemonsStore.setState({ daemons: [] })
  let first = 0
  let second = 0
  const paired = () => HttpResponse.json({ device_name: 'Phone', token: 'sample', daemon_name: 'Box' })
  server.use(
    http.get('*/config.json', () => HttpResponse.json({})),
    http.post('https://one.example/v1/pair/claim', () => {
      first++
      return paired()
    }),
    http.post('https://two.example/v1/pair/claim', () => (++second === 1 ? HttpResponse.error() : paired())),
    http.get('*/v1/settings', () => HttpResponse.json(LISTED)),
    http.get('*/v1/nodes', () => HttpResponse.json([])),
    http.get('*/v1/me', () => HttpResponse.error()),
  )
  await open('device')
  fireEvent.click(await screen.findByRole('button', { name: 'Add a daemon' }))
  fireEvent.click(screen.getByRole('tab', { name: 'Link' }))
  const link = buildPairLink('https://app.example', [
    { url: 'https://one.example', code: 'FIRST' },
    { url: 'https://two.example', code: 'SECOND' },
  ])
  fireEvent.change(screen.getByLabelText('Pairing link'), { target: { value: link } })
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
  fireEvent.click(screen.getByRole('button', { name: 'Pair 2 daemons' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  await waitFor(() => expect(within(screen.getByRole('dialog', { name: 'Add a daemon' })).getAllByText('Paired')).toHaveLength(2))
  expect([first, second]).toEqual([1, 2])
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(screen.queryByRole('dialog', { name: 'Add a daemon' })).toBeNull()
  useDaemonsStore.setState({ daemons: [] })
})
