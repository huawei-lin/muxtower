import { render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { wrapper } from '@/test/render'
import { usePlanUsagePrefs } from '@/features/plan-usage/store'
import { claude, codex, fakeHub, minutes } from '@/features/plan-usage/test/hub'
import { PlanAccounts } from './plan-accounts'

beforeEach(() => usePlanUsagePrefs.setState({ threshold: 80, seen: [] }))

const section = () => render(<PlanAccounts />, { wrapper: wrapper() })

it('lists each account with its key, machines, windows and per-model limits', async () => {
  fakeHub({ enabled: true, accounts: [claude(), codex({ observed_at: minutes(-12) })] })
  section()
  const max = await screen.findByRole('region', { name: 'Claude' })
  expect(within(max).getByText('account a7f3')).toBeInTheDocument()
  expect(within(max).getByText('build-box · mini')).toBeInTheDocument()
  expect(within(max).getByText('Per model')).toBeInTheDocument()
  expect(within(max).getByRole('meter', { name: 'Week, Opus' })).toHaveAttribute('aria-valuenow', '61')
  expect(within(screen.getByRole('region', { name: 'Codex' })).getByText('As of 12 min ago')).toBeInTheDocument()
})

it('says plan usage is off, and lists nothing, while it is', async () => {
  fakeHub({ enabled: false, accounts: [claude()] })
  section()
  expect(await screen.findByText('Plan usage is off: no machine checks.')).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Claude' })).toBeNull()
})

it('lists Antigravity accounts alongside Claude and Codex', async () => {
  fakeHub({
    enabled: true,
    accounts: [
      {
        provider: 'antigravity',
        provider_label: 'Antigravity',
        account: 'abcd1234',
        default: true,
        plan: null,
        observed_at: minutes(-1),
        limited_until: null,
        machines: [{ machine: 'build-box', reported_at: minutes(-1) }],
        windows: [
          { id: 'gemini-5h', kind: 'session', label: '5-hour, Gemini', percent: 5.3, resets_at: minutes(270) },
          { id: 'gemini-weekly', kind: 'weekly', label: 'Week, Gemini', percent: 13.8, resets_at: minutes(9000) },
          { id: '3p-weekly', kind: 'weekly_scoped', label: 'Week, Claude & GPT', model: 'Claude & GPT', percent: 0 },
        ],
      },
    ],
  })
  section()
  const agy = await screen.findByRole('region', { name: 'Antigravity' })
  expect(within(agy).getByText('build-box')).toBeInTheDocument()
  expect(within(agy).getByRole('meter', { name: '5-hour, Gemini' })).toHaveAttribute('aria-valuenow', '5')
  expect(within(agy).getByRole('meter', { name: 'Week, Claude & GPT' })).toHaveAttribute('aria-valuenow', '0')
})

it('says so when no machine has reported an account', async () => {
  fakeHub({ enabled: true, accounts: [] })
  section()
  expect(await screen.findByText('No machine has reported a signed-in Claude, Codex, or Antigravity yet.')).toBeInTheDocument()
})
