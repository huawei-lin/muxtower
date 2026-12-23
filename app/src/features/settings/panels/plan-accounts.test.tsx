import { render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { wrapper } from '@/test/render'
import { usePlanUsagePrefs } from '@/features/plan-usage/store'
import { claude, codex, fakeHub, minutes, win } from '@/features/plan-usage/test/hub'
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

it('says so when no machine has reported an account', async () => {
  fakeHub({ enabled: true, accounts: [] })
  section()
  expect(await screen.findByText('No machine has reported plan usage yet.')).toBeInTheDocument()
})

it('shows native plan windows and groups the second five-hour limit by model', async () => {
  fakeHub({
    enabled: true,
    accounts: [
      {
        provider: 'antigravity',
        provider_label: '',
        account: 'd751abd78a53',
        plan: null,
        default: true,
        machines: [{ machine: 'laptop', reported_at: minutes(-1) }],
        windows: [
          win('session', 42, 180, { id: 'gemini-5h', label: '5-hour, Gemini' }),
          win('session', 61, 180, { id: '3p-5h', model: 'Claude & GPT', label: '5-hour, Claude & GPT' }),
        ],
        limited_until: null,
        observed_at: minutes(-1),
      },
    ],
  })
  section()
  const plan = within(await screen.findByRole('region', { name: 'Antigravity' }))
  expect(screen.getByText(/set its CLI path in config.toml/)).toBeInTheDocument()
  // Used 42 and 61: said as what is left, as Antigravity's own screen does.
  expect(plan.getByRole('meter', { name: '5-hour, Gemini' })).toHaveAttribute('aria-valuenow', '58')
  expect(plan.getByText('Per model')).toBeInTheDocument()
  expect(plan.getByRole('meter', { name: '5-hour, Claude & GPT' })).toHaveAttribute('aria-valuenow', '39')
})
