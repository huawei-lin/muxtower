import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, renderHook, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { useLayoutPrefs } from '@/lib/layout-prefs'
import { wrapper } from '@/test/render'
import { HeaderLinkMenuItems, HeaderLinks, PanesLead, PanesSwitchMenuItems, ShowPanes, ShowSidebarOver, useHeaderLinksMark } from './-panes'

const state = vi.hoisted(() => ({
  items: [] as { status: string }[],
  look: null as string | null,
  needs: 0,
  touch: false,
  split: false,
  dock: false,
}))
vi.mock('@/features/inbox/api/use-inbox', () => ({ useInboxItems: () => state.items }))
vi.mock('@/features/daemons/hooks/use-daemons-need-a-look', () => ({ useDaemonsNeedALook: () => state.look }))
vi.mock('@/features/sessions/hooks/use-session-entries', () => ({ useSessionEntries: () => ({ entries: [] }) }))
vi.mock('@/features/sessions/model/counts', () => ({ facetsOf: () => ({ views: { needs: state.needs } }) }))
vi.mock('@/lib/use-media-query', async (actual) => ({
  ...(await actual<typeof import('@/lib/use-media-query')>()),
  useMediaQuery: (query: string) =>
    query === '(pointer: coarse)' ? state.touch : query.includes('64rem') ? state.dock : query.includes('48rem') ? state.split : false,
}))

beforeEach(() => {
  Object.assign(state, { items: [], look: null, needs: 0, touch: false, split: false, dock: false })
  useLayoutPrefs.setState({ layout: 'full', previous: 'full' })
})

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

it('aggregates folded header links into one mark with daemon alerts taking priority over inbox count', () => {
  expect(renderHook(() => useHeaderLinksMark(false)).result.current).toBeNull()
  expect(renderHook(() => useHeaderLinksMark(true)).result.current).toBeNull()

  state.items = [{ status: 'open' }, { status: 'open' }]
  expect(renderHook(() => useHeaderLinksMark(true)).result.current).toEqual({
    count: 2,
    tone: 'neutral',
    label: 'Inbox, 2 open',
  })

  state.look = 'build-box is unreachable'
  expect(renderHook(() => useHeaderLinksMark(true)).result.current).toEqual({
    alert: true,
    tone: 'attention',
    label: 'build-box is unreachable; Inbox, 2 open',
  })
})

it('renders folded Inbox, Daemons, and Layout items inside the menu and hides the inline switch when requested', async () => {
  state.split = true
  state.dock = true
  state.items = [{ status: 'open' }]
  state.look = 'build-box is unreachable'
  useLayoutPrefs.setState({ layout: 'list' })

  await at(
    '/',
    <>
      <PanesLead list={false} daemons={false} showSwitch={false} />
      <DropdownMenu open>
        <DropdownMenuTrigger asChild>
          <button type="button">Menu</button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <HeaderLinkMenuItems />
          <PanesSwitchMenuItems />
        </DropdownMenuContent>
      </DropdownMenu>
    </>,
  )

  expect(screen.queryByRole('radiogroup', { name: 'Layout' })).toBeNull()
  expect(screen.getByRole('menuitem', { name: /Inbox/ })).toHaveTextContent('1 open')
  expect(screen.getByRole('menuitem', { name: /Daemons/ })).toHaveTextContent('build-box is unreachable')
  const fullItem = screen.getByRole('menuitemradio', { name: 'Sidebar, list and session' })
  expect(screen.getByRole('menuitemradio', { name: 'List and session' })).toHaveAttribute('aria-checked', 'true')
  fireEvent.click(fullItem)
  expect(useLayoutPrefs.getState().layout).toBe('full')
})
