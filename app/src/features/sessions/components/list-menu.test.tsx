import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { wrapper } from '@/test/render'
import type { GroupBy } from '../model/query'
import { useListPrefs } from '../store'
import { ListMenu } from './list-controls'

beforeEach(() => useListPrefs.setState({ group: null }))

async function open(group: GroupBy, has: { agents: boolean; accounts: boolean }) {
  const root = createRootRoute({
    component: () => <ListMenu query={{ view: 'all', group }} unread={[]} agents={has.agents} accounts={has.accounts} size="sm" />,
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  const trigger = await screen.findByRole('button', { name: 'List options' })
  fireEvent.pointerDown(trigger, { button: 0, pointerType: 'mouse' })
  return { router, menu: await screen.findByRole('menu') }
}

it('lists each grouping with its one line, in the table’s order; Agent and Account only where there is a choice', async () => {
  const { menu } = await open('project', { agents: false, accounts: false })
  const items = within(menu).getAllByRole('menuitemradio')
  expect(items.map((i) => i.querySelector('[data-detail]') !== null)).toEqual(items.map(() => true))
  // Found by its label; its line is its description.
  expect(within(menu).getByRole('menuitemradio', { name: 'Machine' })).toHaveAccessibleDescription('Each machine, then its folders')
  expect(items.map((i) => i.textContent)).toEqual([
    'ProjectEach project, across all machines',
    'StatusNeeds you, working, idle and the rest',
    "RoleEach session's team role",
    'MachineEach machine, then its folders',
    'SourceStarted here, found in tmux, or Remote Control',
    'No groupingOne list: what needs you, then the latest',
  ])
  expect(within(menu).getByRole('menuitemradio', { name: 'Project' })).toHaveAttribute('aria-checked', 'true')
})

it('offers Agent and Account where sessions differ in them', async () => {
  const { menu } = await open('status', { agents: true, accounts: true })
  const labels = within(menu)
    .getAllByRole('menuitemradio')
    .map((i) => i.getAttribute('aria-labelledby') && document.getElementById(i.getAttribute('aria-labelledby')!)?.textContent)
  expect(labels).toEqual(['Project', 'Status', 'Role', 'Machine', 'Agent', 'Source', 'Account', 'No grouping'])
})

it('a pick is kept on the device and put in the URL', async () => {
  const { menu, router } = await open('project', { agents: false, accounts: false })
  fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Machine' }))
  expect(useListPrefs.getState().group).toBe('device')
  expect(router.state.location.search).toMatchObject({ group: 'device' })
})
