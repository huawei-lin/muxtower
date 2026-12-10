import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { wrapper } from '@/test/render'
import { HeaderLinks, PanesLead, ShowPanes, ShowSidebarOver } from './-panes'

const state = vi.hoisted(() => ({
  items: [] as { status: string }[],
  look: null as string | null,
  needs: 0,
  touch: false,
  approvals: 0,
}))
vi.mock('@/features/inbox/api/use-inbox', () => ({ useInboxItems: () => state.items }))
vi.mock('@/features/triggers/api/use-triggers', () => ({ usePendingApprovals: () => state.approvals }))
vi.mock('@/features/daemons/hooks/use-daemons-need-a-look', () => ({ useDaemonsNeedALook: () => state.look }))
vi.mock('@/features/sessions/hooks/use-session-entries', () => ({ useSessionEntries: () => ({ entries: [] }) }))
vi.mock('@/features/sessions/model/counts', () => ({ facetsOf: () => ({ views: { needs: state.needs } }) }))
vi.mock('@/lib/use-media-query', async (actual) => ({
  ...(await actual<typeof import('@/lib/use-media-query')>()),
  useMediaQuery: (query: string) => (query === '(pointer: coarse)' ? state.touch : false),
}))

beforeEach(() => Object.assign(state, { items: [], look: null, needs: 0, touch: false, approvals: 0 }))

/** `ui` at `/`, with the Inbox and Daemons routes beside it, the router at `path`. */
async function at(path: string, ui: ReactNode) {
  const root = createRootRoute({
    component: () => (
      <div data-testid="shown">
        {ui}
        <Outlet />
      </div>
    ),
  })
  const page = (p: string) => createRoute({ getParentRoute: () => root, path: p, component: () => null })
  const routeTree = root.addChildren([page('/'), page('/inbox'), page('/daemons')])
  const router = createRouter({ routeTree, history: createMemoryHistory({ initialEntries: [path] }) })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return (await screen.findAllByTestId('shown')).at(-1)!
}

const inbox = () => screen.getByRole('link', { name: /^Inbox/ })
const daemons = () => screen.getByRole('link', { name: /^Daemons/ })
const mark = (el: HTMLElement) => el.querySelector('[data-component="corner mark"]')

it('links to the Inbox and the Daemons page, marked while on it', async () => {
  await at('/inbox', <HeaderLinks />)
  expect(inbox()).toHaveAttribute('href', '/inbox')
  expect(daemons()).toHaveAttribute('href', '/daemons')
  expect(inbox()).toHaveAttribute('aria-current', 'page')
  expect(inbox()).toHaveAttribute('data-status', 'active')
  expect(daemons()).not.toHaveAttribute('aria-current')
})

it('the Inbox carries its open count, as the sidebar does; none at 0', async () => {
  state.items = [{ status: 'open' }, { status: 'open' }, { status: 'handed' }, { status: 'open' }]
  await at('/', <HeaderLinks />)
  expect(inbox()).toHaveAccessibleName('Inbox, 3 open')
  expect(mark(inbox())).toHaveTextContent('3')
  expect(inbox()).toHaveAttribute('data-badge', 'count')
  expect(mark(inbox())).toHaveAttribute('data-tone', 'neutral') // a tally, quiet as in the sidebar: not the attention tone
})

it("the Inbox's count includes the triggers waiting for the owner's approval", async () => {
  state.items = [{ status: 'open' }]
  state.approvals = 2
  await at('/', <HeaderLinks />)
  expect(inbox()).toHaveAccessibleName('Inbox, 3 open')
})

it('no badge on the Inbox with nothing open, no dot on Daemons while all is well', async () => {
  state.items = [{ status: 'handed' }]
  await at('/', <HeaderLinks />)
  expect(inbox()).toHaveAccessibleName('Inbox')
  expect(mark(inbox())).toBeNull()
  expect(daemons()).toHaveAccessibleName('Daemons')
  expect(mark(daemons())).toBeNull()
})

it('Daemons has a dot when a daemon wants a look', async () => {
  state.look = 'build-box is unreachable'
  await at('/', <HeaderLinks />)
  expect(daemons()).toHaveAccessibleName('Daemons (build-box is unreachable)') // the reason, as the sidebar's Daemons entry gives it
  expect(daemons()).toHaveAttribute('title', 'Daemons (build-box is unreachable)')
  expect(daemons()).toHaveAttribute('data-badge', 'dot')
  expect(mark(daemons())).toHaveTextContent('')
  expect(mark(daemons())).toHaveAttribute('data-tone', 'attention')
})

it('touch-sized where the main pointer is a finger', async () => {
  await at('/', <HeaderLinks />)
  expect(inbox().className).toMatch(/\bsize-8\b/)
  state.touch = true
  await at('/daemons', <HeaderLinks />)
  expect(screen.getAllByRole('link', { name: /^Daemons/ }).at(-1)!.className).toMatch(/\bsize-10\b/)
})

it('beside the links, the panel-left counts the sessions that need you, without the daemon’s dot', async () => {
  state.look = 'build-box is unreachable'
  state.needs = 2
  await at('/', <PanesLead list={false} daemons={false} />)
  const toggle = screen.getByRole('button', { name: 'Show the sidebar (2 need you)' })
  expect(mark(toggle)).toHaveTextContent('2')
  state.needs = 0
  await at('/', <ShowPanes list={false} daemons={false} />)
  const quiet = screen.getAllByRole('button', { name: 'Show the sidebar' }).at(-1)!
  expect(mark(quiet)).toBeNull()
})

it('elsewhere (no links beside it), the panel-left still has the dot for a daemon', async () => {
  state.look = 'build-box is unreachable'
  await at('/', <ShowPanes list />)
  const toggle = screen.getByRole('button', { name: 'Show sessions (build-box is unreachable)' })
  expect(toggle).toHaveAttribute('data-badge', 'dot')
})

it('on a phone over a session, the list’s panel-left leaves the dot to the Daemons link', async () => {
  state.look = 'build-box is unreachable'
  await at('/', <ShowSidebarOver />)
  const toggle = screen.getByRole('button', { name: 'Show the sidebar' })
  expect(mark(toggle)).toBeNull()
})
