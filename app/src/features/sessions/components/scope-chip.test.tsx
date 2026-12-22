import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { ScopeChip } from './list-controls'

it.each([
  ['~/projects/shop', 'build-box › shop', '~/projects/shop'],
  // An old link to only the sessions right in a folder: said as the list's title says it.
  ['~/projects/:other', 'build-box › Directly in projects', 'Directly in ~/projects'],
])('says the folder the list is narrowed to: %s', async (folder, label, title) => {
  const root = createRootRoute({
    component: () => (
      <ScopeChip query={{ view: 'all', group: 'project', device: 'build-box', folder }} search={{ device: 'build-box', folder }} />
    ),
  })
  render(<RouterProvider router={createRouter({ routeTree: root, history: createMemoryHistory() })} />)
  const chip = await screen.findByRole('link', { name: `Show everything, not only ${label}` })
  expect(chip).toHaveTextContent(label)
  expect(chip).toHaveAttribute('title', title)
})
