import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { fakeHub, item } from '@/features/inbox/test/hub'
import { preloadRoute, wrapper } from '@/test/render'
import { Route } from './inbox'

const state = vi.hoisted(() => ({ split: true }))
vi.mock('@/lib/use-media-query', async (actual) => {
  const real = await actual<typeof import('@/lib/use-media-query')>()
  return { ...real, useMediaQuery: (query: string) => (query === real.SPLIT_QUERY ? state.split : false) }
})
vi.mock('../-inbox-directory', () => ({
  useInboxDirectory: () => ({ projects: [{ name: 'acme/web', hue: 1 }], sessionName: () => undefined }),
}))

// The page's own chunk, loaded before the tests time it (`preloadRoute`).
beforeAll(() => preloadRoute(Route), 60_000)
beforeEach(() => void (state.split = true))

// The real page, under the ids the app's route tree gives it.
function openInbox() {
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions' })
  const page = createRoute({ getParentRoute: () => layout, path: 'inbox', component: Route.options.component })
  const home = createRoute({ getParentRoute: () => layout, path: '/', component: () => <p>the list</p> })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page, home])]),
    history: createMemoryHistory({ initialEntries: ['/inbox'] }),
  })
  const Wrapper = wrapper()
  return render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
}

it('on a phone, Todo is a sheet over the list, with its own Add to Todo', async () => {
  state.split = false
  fakeHub([item(1, 'Review spacing tokens for dense tables')])
  openInbox()
  const sheet = await screen.findByRole('dialog', { name: 'Todo' }, { timeout: 10_000 })
  expect(sheet).toHaveAccessibleDescription('Tasks across projects')
  expect(await screen.findByText('Review spacing tokens for dense tables')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add to Todo' })).toBeInTheDocument()
})

it('where a session would open beside the list, Todo is a pane there, not a sheet', async () => {
  fakeHub([item(1, 'Review spacing tokens for dense tables')])
  openInbox()
  expect(await screen.findByRole('heading', { name: 'Todo' }, { timeout: 10_000 })).toBeInTheDocument()
  expect(await screen.findByText('Review spacing tokens for dense tables')).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).toBeNull()
})
