import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { endedIncidents, nodeIncident, openIncident, summaryOf } from '@/fixtures/security'
import type { IncidentSummary, InboxItem } from '@/lib/api/types'
import { renderInRouter } from '../test/hub'
import { SecurityRow } from './security-row'

// 15:00 on a Monday, this device's zone: the fixtures' times are relative to it.
const NOW = new Date(2026, 11, 21, 15, 0).getTime()
const iso = (minutesAgo: number) => new Date(NOW - minutesAgo * 60_000).toISOString()

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
})
afterEach(() => vi.useRealTimers())

function itemOf(security: IncidentSummary, more: Omit<Partial<InboxItem>, 'security'> = {}): InboxItem & { security: IncidentSummary } {
  return {
    id: 9, text: 'Failed sign-ins on build-box: …', project: null, status: 'open', created_at: iso(58), updated_at: iso(4),
    order: 1, version: 3, done_at: null, due: null, due_has_time: false, due_state: 'none', on_due: 'remind',
    due_target: null, due_fired_at: null, handed: null, security, ...more,
  } // prettier-ignore
}

const actions = () => ({ done: vi.fn(), remove: vi.fn() })
const show = (item: InboxItem & { security: IncidentSummary }, acts = actions()) => {
  const router = renderInRouter(
    <ul>
      <SecurityRow item={item} actions={acts} />
    </ul>,
  )
  return { router, acts }
}
const row = () => screen.getByRole('listitem', { name: /^Security incident/ })
const tags = () =>
  within(within(row()).getByRole('list', { name: 'Addresses' }))
    .getAllByRole('listitem')
    .map((li) => li.textContent)

it('shows an open incident: the last hour, since when, its peak, the whole count, how fresh, each address', async () => {
  show(itemOf(summaryOf(openIncident(NOW))))
  expect(await screen.findByText('132 failed sign-ins in the last hour from 3 addresses')).toBeInTheDocument()
  expect(row()).toHaveAttribute('data-security', 'open')
  expect(within(row()).getByText('Open since 14:02 · peak 61 in 10 min at 14:20 · 1,204 in all · updated 4m ago')).toBeInTheDocument()
  expect(tags()).toEqual([
    '203.0.113.57 × 1,062 · internet, via proxy',
    '203.0.113.201 × 120 · internet, via proxy',
    '198.51.100.8 × 22 · internet',
  ])
  expect(within(row()).queryByText('Ended')).toBeNull()
})

it('says an ended incident ended, with the whole of it', async () => {
  const [yesterday] = endedIncidents(NOW)
  show(itemOf(summaryOf(yesterday!)))
  expect(await screen.findByText('Ended: 48 failed sign-ins from 1 address')).toBeInTheDocument()
  expect(row()).toHaveAttribute('data-security', 'ended')
  expect(within(row()).getByText('Ended')).toBeInTheDocument()
  expect(
    within(row()).getByText('Yesterday 03:11 to Yesterday 04:35 · peak 29 in 10 min at Yesterday 03:20 · ended Yesterday 05:35'),
  ).toBeInTheDocument()
})

it("names a joined computer's incident, and has no History here: its history is kept there", async () => {
  show(itemOf(nodeIncident(NOW, 'laptop')))
  expect(await screen.findByText(/^On laptop · Open since 14:35/)).toBeInTheDocument()
  expect(within(row()).getByText('Its history is kept on laptop.')).toBeInTheDocument()
  expect(within(row()).queryAllByRole('link', { name: /History/ })).toEqual([])
})

it('says the addresses passed the cap, and how many more there were', async () => {
  const flood = endedIncidents(NOW)[3]!
  show(itemOf(summaryOf(flood)))
  expect(await screen.findByText('Ended: 25,310 failed sign-ins from 4,096+ addresses')).toBeInTheDocument()
  expect(tags()).toHaveLength(9)
  expect(tags().at(-1)).toBe('and more (over 4,096)')
})

it("shows a forwarded address that was no IP, and a proxy's own address as can't tell", async () => {
  const pairing = endedIncidents(NOW)[1]!
  show(itemOf(summaryOf(pairing)))
  await screen.findByText('Ended: 17 failed sign-ins from 2 addresses')
  expect(tags()).toEqual(['2001:db8:4f2a:10::/64 × 11 · internet', 'invalid address × 6 · not an IP, via proxy'])
})

it("says when it can't tell where the attempts came from (a proxy that forwarded no client)", async () => {
  show(itemOf(summaryOf(endedIncidents(NOW)[2]!)))
  await screen.findByText('Ended: 26 failed sign-ins from 1 address')
  expect(tags()).toEqual(["127.0.0.1 × 26 · can't tell: the proxy sent no client"])
})

it('opens the history at this incident', async () => {
  const { router } = show(itemOf(summaryOf(openIncident(NOW))))
  // Two links, one drawn at a width (beside the row from `sm`, under it on a phone): jsdom has no CSS.
  fireEvent.click((await screen.findAllByRole('link', { name: 'History' }))[0]!)
  expect(await screen.findByText('history of incident 7')).toBeInTheDocument()
  expect(router.state.location.pathname).toBe('/settings/security/history')
})

it('is done and deleted as any item, from its menu', async () => {
  const item = itemOf(summaryOf(openIncident(NOW)))
  const { acts } = show(item)
  const menu = async () => {
    fireEvent.keyDown(within(row()).getByRole('button', { name: 'More for this incident' }), { key: 'Enter' })
    return screen.findByRole('menu')
  }
  await screen.findByText(/failed sign-ins in the last hour/)
  fireEvent.click(within(await menu()).getByRole('menuitem', { name: 'Done' }))
  expect(acts.done).toHaveBeenCalledWith(item, true)
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull())
  fireEvent.click(within(await menu()).getByRole('menuitem', { name: 'Delete' }))
  expect(acts.remove).toHaveBeenCalledWith(item)
})
