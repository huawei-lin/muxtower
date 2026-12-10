import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, renderHook, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { useLayoutPrefs } from '@/lib/layout-prefs'
import { wrapper } from '@/test/render'
import { HeaderLinkMenuItems, HeaderLinks, PanesSwitchMenuItems, ShowPanes, ShowSidebarOver, useHeaderLinksMark } from './-panes'

const state = vi.hoisted(() => ({
  look: null as string | null,
  needs: 0,
  touch: false,
  split: false,
  dock: false,
}))
vi.mock('@/features/daemons/hooks/use-daemons-need-a-look', () => ({ useDaemonsNeedALook: () => state.look }))
vi.mock('@/features/sessions/hooks/use-session-entries', () => ({ useSessionEntries: () => ({ entries: [] }) }))
vi.mock('@/features/sessions/model/counts', () => ({ facetsOf: () => ({ views: { needs: state.needs } }) }))
vi.mock('@/lib/use-media-query', async (actual) => ({
  ...(await actual<typeof import('@/lib/use-media-query')>()),
  useMediaQuery: (query: string) =>
    query === '(pointer: coarse)' ? state.touch : query.includes('64rem') ? state.dock : query.includes('48rem') ? state.split : false,
}))

beforeEach(() => {
  Object.assign(state, { look: null, needs: 0, touch: false, split: false, dock: false })
  useLayoutPrefs.setState({ layout: 'full', previous: 'full' })
})

/** `ui` at `/`, with the Inbox and Settings routes beside it, the router at `path`. */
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
  const routeTree = root.addChildren([page('/'), page('/inbox'), page('/settings')])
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
const daemons = () => screen.getByRole('link', { name: /^Settings/ })
const mark = (el: HTMLElement) => el.querySelector('[data-component="corner mark"]')

it('links to the Inbox and the Settings page, marked while on it', async () => {
  await at('/inbox', <HeaderLinks />)
  expect(inbox()).toHaveAttribute('href', '/inbox')
  expect(daemons()).toHaveAttribute('href', '/settings')
  expect(inbox()).toHaveAttribute('aria-current', 'page')
  expect(inbox()).toHaveAttribute('data-status', 'active')
  expect(daemons()).not.toHaveAttribute('aria-current')
})

it('the Inbox carries no count, whatever is open; no dot on Settings while all is well', async () => {
  await at('/', <HeaderLinks />)
  expect(inbox()).toHaveAccessibleName('Inbox')
  expect(inbox()).toHaveAttribute('title', 'Inbox')
  expect(inbox()).not.toHaveAttribute('data-badge')
  expect(mark(inbox())).toBeNull()
  expect(daemons()).toHaveAccessibleName('Settings')
  expect(mark(daemons())).toBeNull()
})

it('Settings has a dot when a daemon wants a look', async () => {
  state.look = 'build-box is unreachable'
  await at('/', <HeaderLinks />)
  expect(daemons()).toHaveAccessibleName('Settings (build-box is unreachable)') // the reason, as the sidebar's Settings entry gives it
  expect(daemons()).toHaveAttribute('title', 'Settings (build-box is unreachable)')
  expect(daemons()).toHaveAttribute('data-badge', 'dot')
  expect(mark(daemons())).toHaveTextContent('')
})

it('one size with the panel-left beside them, the pointer’s: 32 px and a 16 px glyph with a mouse, 40 and 20 for a finger', async () => {
  const sizes = () =>
    [...screen.getAllByTestId('shown').at(-1)!.querySelectorAll('[data-header-control]')].map((el) =>
      el.className
        .split(/\s+/)
        .filter((c) => /^size-\d+$|^\[&_svg\]:size-\d+$/.test(c))
        .sort()
        .join(' '),
    )
  const row = (
    <>
      <ShowPanes list={false} daemons={false} />
      <HeaderLinks />
    </>
  )
  await at('/', row)
  expect(sizes()).toEqual(Array(3).fill('[&_svg]:size-4 size-8'))
  state.touch = true
  await at('/settings', row)
  expect(sizes()).toEqual(Array(3).fill('[&_svg]:size-5 size-10'))
})

it('beside the links, the panel-left counts the sessions that need you, without the daemon’s dot', async () => {
  state.look = 'build-box is unreachable'
  state.needs = 2
  await at('/', <ShowPanes list={false} daemons={false} />)
  expect(screen.queryByRole('radiogroup', { name: 'Layout' })).toBeNull() // the layout switch is the sidebar's only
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

it('on a phone over a session, the list’s panel-left leaves the dot to the Settings link', async () => {
  state.look = 'build-box is unreachable'
  await at('/', <ShowSidebarOver />)
  const toggle = screen.getByRole('button', { name: 'Show the sidebar' })
  expect(mark(toggle)).toBeNull()
})

it('aggregates folded header links into one mark when a daemon wants a look', () => {
  expect(renderHook(() => useHeaderLinksMark(false)).result.current).toBeNull()
  expect(renderHook(() => useHeaderLinksMark(true)).result.current).toBeNull()

  state.look = 'build-box is unreachable'
  expect(renderHook(() => useHeaderLinksMark(false)).result.current).toBeNull()
  expect(renderHook(() => useHeaderLinksMark(true)).result.current).toEqual({
    alert: true,
    label: 'build-box is unreachable',
  })
})

it('renders folded Inbox, Settings, and Layout items inside the menu', async () => {
  state.split = true
  state.dock = true
  state.look = 'build-box is unreachable'
  useLayoutPrefs.setState({ layout: 'list' })

  await at(
    '/',
    <DropdownMenu open>
      <DropdownMenuTrigger asChild>
        <button type="button">Menu</button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <HeaderLinkMenuItems />
        <PanesSwitchMenuItems />
      </DropdownMenuContent>
    </DropdownMenu>,
  )

  expect(screen.getByRole('menuitem', { name: /Inbox/ })).toBeInTheDocument()
  expect(screen.getByRole('menuitem', { name: /Settings/ })).toHaveTextContent('build-box is unreachable')
  const fullItem = screen.getByRole('menuitemradio', { name: 'Sidebar, list and session' })
  expect(screen.getByRole('menuitemradio', { name: 'List and session' })).toHaveAttribute('aria-checked', 'true')
  fireEvent.click(fullItem)
  expect(useLayoutPrefs.getState().layout).toBe('full')
})
