import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { wrapper } from '@/test/render'
import { usePlanUsagePrefs } from '../store'
import { claude, fakeHub, minutes, win, workClaude } from '../test/hub'
import { PlanAccounts } from '@/features/settings/panels/plan-accounts'

beforeEach(() => {
  localStorage.clear()
  usePlanUsagePrefs.setState({ threshold: 80, seen: [], othersOpen: false })
})

const section = () => render(<PlanAccounts />, { wrapper: wrapper() })
const toggle = () => screen.findByRole('button', { name: 'Other accounts' })

it('keeps the Default accounts as they were and folds the configured ones under "Other accounts"', async () => {
  fakeHub({ enabled: true, accounts: [claude(), workClaude()] })
  section()
  expect(await screen.findByRole('region', { name: 'Claude' })).toBeInTheDocument()
  expect(await toggle()).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('region', { name: 'Claude · work' })).toBeNull()
  expect(screen.queryByRole('list', { name: 'Accounts at a limit' })).toBeNull() // nothing pressing: one line only
  fireEvent.click(await toggle())
  const work = await screen.findByRole('region', { name: 'Claude · work' })
  expect(within(work).getByRole('heading', { name: 'Claude · work' })).toBeInTheDocument()
  expect(within(work).getByText('build-box (work)')).toBeInTheDocument()
  expect(within(work).getByRole('meter', { name: 'Week, all models' })).toHaveAttribute('aria-valuenow', '35')
})

it('remembers on this device whether it is open', async () => {
  fakeHub({ enabled: true, accounts: [claude(), workClaude()] })
  const { unmount } = section()
  fireEvent.click(await toggle())
  expect(usePlanUsagePrefs.getState().othersOpen).toBe(true)
  expect(JSON.parse(localStorage.getItem('muxtower.plan-usage')!).state.othersOpen).toBe(true)
  unmount()
  section()
  expect(await toggle()).toHaveAttribute('aria-expanded', 'true')
  expect(await screen.findByRole('region', { name: 'Claude · work' })).toBeInTheDocument()
})

it('folded, an account limited or at the threshold still says so in one line', async () => {
  const limited = workClaude({ limited_until: minutes(72), windows: [win('session', 100, 72)] })
  const near = workClaude({ account: 'f00dfeed0001', label: 'side', windows: [win('session', 85, 40), win('weekly', 10, 900)] })
  const calm = workClaude({ account: 'c0ffee000002', label: 'calm' })
  fakeHub({ enabled: true, accounts: [claude(), limited, near, calm] })
  section()
  const lines = await screen.findByRole('list', { name: 'Accounts at a limit' })
  const said = within(lines)
    .getAllByRole('listitem')
    .map((li) => li.textContent)
  expect(said).toEqual(['Claude · work limited · 1h12m', 'Claude · side 5h 85%'])
  expect(screen.queryByRole('region', { name: 'Claude · work' })).toBeNull()
  fireEvent.click(await toggle())
  expect(screen.queryByRole('list', { name: 'Accounts at a limit' })).toBeNull() // open, each says it in full
  expect(screen.getByRole('region', { name: 'Claude · work' })).toHaveTextContent(/Limited until/)
})

it('lists a configured account a machine cannot read, and why', async () => {
  fakeHub({
    enabled: true,
    accounts: [claude()],
    logins: [
      {
        machine: 'mini',
        provider: 'codex',
        provider_label: 'Codex',
        runtime: 'codex',
        account_id: 'personal',
        account_label: 'personal',
        state: 'expired',
      },
    ],
  })
  section()
  fireEvent.click(await toggle())
  const unread = await screen.findByRole('list', { name: 'Accounts not read' })
  expect(unread).toHaveTextContent('Codex · personal on mini: login expired, sign in again')
})

it('a subscription read as Default on one machine and a configured account on another is one account', async () => {
  const both = claude({
    machines: [
      { machine: 'build-box', reported_at: minutes(-1), account_id: 'work', account_label: 'work' },
      { machine: 'mini', reported_at: minutes(-2) },
    ],
  })
  fakeHub({ enabled: true, accounts: [both] })
  section()
  const max = await screen.findByRole('region', { name: 'Claude' })
  expect(within(max).getByText('build-box (work) · mini')).toBeInTheDocument()
  await act(async () => {})
  expect(screen.queryByRole('button', { name: 'Other accounts' })).toBeNull()
})
