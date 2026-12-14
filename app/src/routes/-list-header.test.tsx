import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useLayoutPrefs } from '@/lib/layout-prefs'
import { PHONE_QUERY, SIDEBAR_QUERY, SPLIT_QUERY, TOUCH_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './_sessions'

// The list's header, its first row: where the sidebar is not docked, the panel-left, the title and its count,
// then the Inbox and Settings, List options and New session, every icon control one `HeaderButton` of the
// pointer's size; docked, the sidebar has the links and the header does not. (How the row fits at 360 px, the
// gaps and the corner dot's place are a browser's to measure.)

vi.mock('@/features/daemons/hooks/use-daemons-need-a-look', () => ({ useDaemonsNeedALook: () => null }))

// The page's own chunk, loaded before the tests time it (`preloadRoute`).
beforeAll(() => preloadRoute(Route), 60_000)

/** The media queries this screen matches. */
function screenIs(...matching: string[]) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: matching.includes(query),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
}
const PHONE = [PHONE_QUERY, TOUCH_QUERY]
const DESKTOP = [SPLIT_QUERY, SIDEBAR_QUERY]

beforeEach(() => {
  useLayoutPrefs.setState({ layout: 'full', previous: 'full' })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json([
        wholeSession({ id: 'a', name: 'Plan the launch', cwd: '/home/me/web' }),
        wholeSession({ id: 'b', name: 'Fix the build', cwd: '/home/me/api' }),
      ]),
    ),
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ groups: [] })),
    http.get(`${DAEMON_URL}/v1/usage`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
  )
})
afterEach(() => vi.unstubAllGlobals())

/** The real list, under the ids the app's route tree gives it. */
function openList() {
  addDaemon()
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions', component: Route.options.component })
  const home = createRoute({ getParentRoute: () => layout, path: '/', component: () => null })
  const page = (path: string) => createRoute({ getParentRoute: () => root, path, component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([home]), page('/inbox'), page('/settings')]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  const Wrapper = wrapper()
  return render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
}

const header = () => document.querySelector('[data-component="session list"] header') as HTMLElement
/** The header's icon controls, left to right, by name (a count or a reason after the name left out). */
const controls = () =>
  [...header().querySelectorAll('[data-header-control]')].map((el) => el.getAttribute('aria-label')?.replace(/ \(.*\)$/, ''))
const sizes = () =>
  [...header().querySelectorAll('[data-header-control]')].map((el) =>
    el.className
      .split(/\s+/)
      .filter((c) => /^size-\d+$|^\[&_svg\]:size-\d+$/.test(c))
      .sort()
      .join(' '),
  )

it('on a phone: the panel-left, the title, then Inbox, Settings, List options and New session, all 40 px; no layout switch', async () => {
  screenIs(...PHONE)
  openList()
  const title = await screen.findByRole('heading', { level: 1, name: 'All sessions' }, { timeout: 10_000 })
  expect(controls()).toEqual(['Show the sidebar', 'Inbox', 'Settings', 'List options', 'New session'])
  expect(sizes()).toEqual(Array(5).fill('[&_svg]:size-5 size-10'))
  expect(within(header()).queryByRole('radiogroup', { name: 'Layout' })).toBeNull() // the switch is the sidebar's
  // The title, then the count of what is listed.
  expect(await within(header()).findByText('2 sessions')).toBeInTheDocument()
  expect(title.className).toContain('truncate') // a long title is cut, never wrapped
  expect(within(header()).getByRole('link', { name: 'Inbox' })).toHaveAttribute('href', '/inbox') // no count on it
  expect(within(header()).getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings')
})

it('with a mouse on a narrow screen: the same row at 32 px, a 16 px glyph', async () => {
  screenIs(PHONE_QUERY)
  openList()
  await screen.findByRole('heading', { level: 1, name: 'All sessions' }, { timeout: 10_000 })
  expect(controls()).toEqual(['Show the sidebar', 'Inbox', 'Settings', 'List options', 'New session'])
  expect(sizes()).toEqual(Array(5).fill('[&_svg]:size-4 size-8'))
})

it('with the sidebar docked: no Inbox or Settings link and no panel-left in the header, New session still there', async () => {
  screenIs(...DESKTOP)
  openList()
  await screen.findByRole('heading', { level: 1, name: 'All sessions' }, { timeout: 10_000 })
  expect(controls()).toEqual(['List options', 'New session'])
  expect(within(header()).queryByRole('link', { name: /^Inbox/ })).toBeNull()
  expect(within(header()).queryByRole('link', { name: /^Settings/ })).toBeNull()
})
