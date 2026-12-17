import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { focusManager } from '@tanstack/react-query'
import { beforeEach, expect, it } from 'vitest'
import { ink } from '@/components/ui/intents'
import { HOLD_MS, HOVER_LEAVE_MS, TIP_HOVER_MS } from '@/components/ui/press'
import { wrapper } from '@/test/render'
import type { PlanUsage } from '@/lib/api/types'
import { useIsland, usePlanUsagePrefs } from '../store'
import { claude, codex, fakeHub, minutes, win, workClaude } from '../test/hub'
import { PlanUsageChip } from './plan-usage-chip'

beforeEach(() => {
  usePlanUsagePrefs.setState({ threshold: 80, seen: [] })
  useIsland.setState({ shown: null })
})

function renderChip(usage: PlanUsage, density: 'full' | 'compact' = 'full') {
  const hub = fakeHub(usage)
  const Wrapper = wrapper()
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <PlanUsageChip density={density} /> }),
    history: createMemoryHistory(),
  })
  return {
    hub,
    ...render(
      <Wrapper>
        <RouterProvider router={router} />
      </Wrapper>,
    ),
  }
}

const chip = () => screen.findByRole('button', { name: 'Plan usage' })

it('shows each account its fullest window, live, where the sidebar is narrow', async () => {
  renderChip({ enabled: true, accounts: [claude(), codex()] })
  const text = (await chip()).textContent
  expect(text).toMatch(/^Claudewk 68%\u2009·\u20092dCodexwk 31%\u2009·\u20094d$/)
})

it("beside the list's search, the account nearest a limit: its fullest window and percent, the warning in the tone", async () => {
  renderChip({ enabled: true, accounts: [claude(), codex({ windows: [win('session', 86, 30), win('weekly', 31, 5000)] })] }, 'compact')
  const it = await chip()
  expect(it).toHaveTextContent(/^5h 86%$/)
  expect(within(it).getByText('86%')).toHaveClass(ink.warning)
})

it('beside the search, below the threshold the percent is in the plain tone; limited, it says for how long', async () => {
  const { unmount } = renderChip({ enabled: true, accounts: [claude()] }, 'compact')
  expect(await chip()).toHaveTextContent(/^wk 68%$/)
  expect(within(await chip()).getByText('68%')).not.toHaveClass(ink.warning)
  unmount()
  renderChip({ enabled: true, accounts: [claude({ limited_until: minutes(72), windows: [win('session', 100, 72)] })] }, 'compact')
  expect(await chip()).toHaveTextContent(/^limited · 1h12m$/)
})

it('says a limit and for how long', async () => {
  renderChip({ enabled: true, accounts: [claude({ limited_until: minutes(72), windows: [win('session', 100, 72)] })] })
  expect(await chip()).toHaveTextContent('Claudelimited · 1h12m')
})

it('shows nothing while off, or with no account', async () => {
  const { unmount } = renderChip({ enabled: false, accounts: [claude()] })
  await waitFor(() => expect(screen.queryByText(/Claude/)).toBeNull())
  unmount()
  renderChip({ enabled: true, accounts: [] })
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Plan usage' })).toBeNull())
})

it('opens every window with its exact reset, and a figure it does not have as "—"', async () => {
  renderChip({ enabled: true, accounts: [claude(), codex({ observed_at: minutes(-12) })] })
  fireEvent.click(await chip())
  const details = await screen.findByRole('dialog', { name: 'Plan usage' })
  const max = within(details).getByRole('region', { name: 'Claude' })
  expect(within(max).getByRole('meter', { name: '5-hour session' })).toHaveAttribute('aria-valuenow', '44')
  // 2h 10m from now is today or, late in the day, tomorrow: either is right, whatever the clock says.
  expect(within(max).getByText(/^Resets (tomorrow )?\d\d:\d\d · in 2h 10m$/)).toBeInTheDocument()
  expect(within(max).getByRole('meter', { name: 'Week, Sonnet' })).not.toHaveAttribute('aria-valuenow')
  expect(within(max).getByText('—')).toBeInTheDocument()
  expect(within(details).getByText('As of 12 min ago')).toBeInTheDocument()
  expect(within(details).getByRole('link', { name: 'Plan usage settings' })).toHaveAttribute(
    'href',
    '/settings/notifications?focus=notifications.plan_usage',
  )
})

it('keeps the Default accounts\' figures with other accounts; one at a limit opens "Other accounts" in its details', async () => {
  renderChip({ enabled: true, accounts: [claude(), codex(), workClaude({ windows: [win('weekly', 99, 60)] })] })
  expect((await chip()).textContent).toMatch(/^Claudewk 68%\u2009·\u20092dCodexwk 31%\u2009·\u20094d$/)
  fireEvent.click(await chip())
  const details = await screen.findByRole('dialog', { name: 'Plan usage' })
  expect(within(details).getByRole('button', { name: 'Other accounts' })).toHaveAttribute('aria-expanded', 'true')
  // Closed by hand, it says the account at its limit in one line beside the heading.
  fireEvent.click(within(details).getByRole('button', { name: 'Other accounts' }))
  expect(within(details).getByRole('list', { name: 'Accounts at a limit' })).toHaveTextContent('Claude · work wk 99%')
})

it('opens on a resting mouse, keeps the focus where it was, and closes once the mouse has left it', async () => {
  renderChip({ enabled: true, accounts: [claude(), codex()] }, 'compact')
  const it = await chip()
  fireEvent.pointerEnter(it, { pointerType: 'mouse' })
  const details = await screen.findByRole('dialog', { name: 'Plan usage' }, { timeout: TIP_HOVER_MS + 1000 })
  expect(within(details).getByRole('region', { name: 'Claude' })).toBeInTheDocument()
  expect(within(details).getByRole('region', { name: 'Codex' })).toBeInTheDocument()
  expect(details).not.toContainElement(document.activeElement as HTMLElement)
  // Over to the popover and back: it stays; off both, it goes.
  fireEvent.pointerLeave(it, { pointerType: 'mouse' })
  fireEvent.pointerEnter(details, { pointerType: 'mouse' })
  await new Promise((r) => setTimeout(r, HOVER_LEAVE_MS + 50))
  expect(screen.getByRole('dialog', { name: 'Plan usage' })).toBeInTheDocument()
  fireEvent.pointerLeave(details, { pointerType: 'mouse' })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Plan usage' })).toBeNull())
})

it('a click while a hover has it open keeps it open, past the mouse leaving', async () => {
  renderChip({ enabled: true, accounts: [claude()] }, 'compact')
  const it = await chip()
  fireEvent.pointerEnter(it, { pointerType: 'mouse' })
  await screen.findByRole('dialog', { name: 'Plan usage' }, { timeout: TIP_HOVER_MS + 1000 })
  fireEvent.click(it)
  fireEvent.pointerLeave(it, { pointerType: 'mouse' })
  await new Promise((r) => setTimeout(r, HOVER_LEAVE_MS + 50))
  expect(screen.getByRole('dialog', { name: 'Plan usage' })).toBeInTheDocument()
  fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Plan usage' })).toBeNull())
})

it('a finger held on it opens it, and the release does not shut it again', async () => {
  renderChip({ enabled: true, accounts: [claude()] }, 'compact')
  const it = await chip()
  fireEvent.pointerDown(it, { pointerType: 'touch', clientX: 5, clientY: 5 })
  await screen.findByRole('dialog', { name: 'Plan usage' }, { timeout: HOLD_MS + 1000 })
  expect(fireEvent.contextMenu(it)).toBe(false) // nor the browser's long-press menu
  fireEvent.pointerUp(it, { pointerType: 'touch' })
  fireEvent.click(it)
  await new Promise((r) => setTimeout(r, 50))
  expect(screen.getByRole('dialog', { name: 'Plan usage' })).toBeInTheDocument()
})

it('the keyboard opens it, and Escape closes it', async () => {
  renderChip({ enabled: true, accounts: [claude()] }, 'compact')
  const it = await chip()
  it.focus()
  fireEvent.click(it) // Enter or Space on a button
  const details = await screen.findByRole('dialog', { name: 'Plan usage' })
  fireEvent.keyDown(details, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Plan usage' })).toBeNull())
  expect(it).toHaveFocus()
})

it('says a new reading while open, in place', async () => {
  const { hub } = renderChip({ enabled: true, accounts: [claude()] }, 'compact')
  fireEvent.click(await chip())
  const details = await screen.findByRole('dialog', { name: 'Plan usage' })
  expect(within(details).getByRole('meter', { name: '5-hour session' })).toHaveAttribute('aria-valuenow', '44')
  // The hub's next reading, read again (as its minute's refresh does; here the page coming back into focus).
  hub.usage = { enabled: true, accounts: [claude({ windows: [win('session', 57, 100), win('weekly', 70, 3000)] })] }
  focusManager.setFocused(false)
  focusManager.setFocused(true)
  await waitFor(() => expect(within(details).getByRole('meter', { name: '5-hour session' })).toHaveAttribute('aria-valuenow', '57'))
  focusManager.setFocused(undefined)
})

it('an Other account over the threshold: the Default figure stays, the chip warns with a dot, its details open Other accounts', async () => {
  usePlanUsagePrefs.setState({ othersOpen: false })
  renderChip({ enabled: true, accounts: [claude(), workClaude({ windows: [win('session', 86, 30), win('weekly', 35, 4000)] })] }, 'compact')
  const it = await chip()
  expect(it).toHaveTextContent(/^wk 68%$/) // the Default account's number
  expect(within(it).getByText('68%')).not.toHaveClass(ink.warning) // that window itself is under the threshold
  expect(it.querySelector('[data-island-tone="warning"]')).not.toBeNull() // the chip in the warn tone
  expect(it.querySelector('[data-island-lead] span[aria-hidden]')).not.toBeNull() // the dot
  expect(it).toHaveAccessibleDescription('An account is at its highlight or limited')
  fireEvent.click(it)
  const details = await screen.findByRole('dialog', { name: 'Plan usage' })
  expect(within(details).getByRole('button', { name: 'Other accounts' })).toHaveAttribute('aria-expanded', 'true')
  expect(within(details).getByRole('region', { name: 'Claude · work' })).toBeInTheDocument()
})

it('every account under the threshold: no dot, the plain tone, Other accounts as this device left them', async () => {
  usePlanUsagePrefs.setState({ othersOpen: false })
  renderChip({ enabled: true, accounts: [claude(), workClaude()] }, 'compact')
  const it = await chip()
  expect(it.querySelector('[data-island-tone="normal"]')).not.toBeNull()
  expect(it.querySelector('[data-island-lead]')).toBeNull()
  fireEvent.click(it)
  const details = await screen.findByRole('dialog', { name: 'Plan usage' })
  expect(within(details).getByRole('button', { name: 'Other accounts' })).toHaveAttribute('aria-expanded', 'false')
})
