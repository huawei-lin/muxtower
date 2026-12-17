import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { useLayoutPrefs, type Layout } from '@/lib/layout-prefs'
import { PHONE_QUERY, SIDEBAR_QUERY, SPLIT_QUERY, TOUCH_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

// The session page's header on its grid (components/ui/header-grid.tsx): the lead zone, holding only what
// shows the panes the layout hides, while it hides the list, none while it shows; on a phone a back chevron
// there and read aloud in the ⋯ menu; the controls the pointer's size (40 px for a finger), the zone's always
// 40; a strip under the header on the same grid. Where each lands in pixels is a browser's to measure.

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))
vi.mock('@/features/daemons/hooks/use-daemons-need-a-look', () => ({ useDaemonsNeedALook: () => null }))

// The page's own chunk (~240 modules, seconds under load), loaded before the tests time it (`preloadRoute`).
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
const DESKTOP = [SPLIT_QUERY, SIDEBAR_QUERY]

const ID = 'web-app'
let session: Session
beforeEach(() => {
  session = wholeSession({
    id: ID,
    name: 'Plan the launch',
    cwd: '/home/me/web',
    project: 'acme/web',
    project_source: 'set',
    team_role: 'worker',
    capabilities: { screen: true, conversation: true },
    last_message: 'Done: the launch plan is in docs/launch.md.',
  } as Partial<Session> as Session)
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([session])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: { 'acme/web': 1 } })),
    http.post(`${DAEMON_URL}/v1/sessions/${ID}/read`, () => new HttpResponse(null, { status: 204 })),
    http.post(`${DAEMON_URL}/v1/sessions/${ID}/resize/release`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${ID}/screen`, () => HttpResponse.json({ text: '' })),
    http.get(`${DAEMON_URL}/v1/sessions/${ID}/conversation`, () =>
      HttpResponse.json({ session_id: ID, latest_seq: 1, items: [{ seq: 1, kind: 'reply', text: 'Previous reply' }] }),
    ),
  )
})
afterEach(() => vi.unstubAllGlobals())

/** The real page, under the ids the app's route tree gives it, in `layout`. */
async function open(layout: Layout = 'full') {
  useLayoutPrefs.setState({ layout, previous: 'full' })
  const daemonId = addDaemon().id
  const root = createRootRoute()
  const shell = createRoute({ getParentRoute: () => root, id: '_sessions' })
  const page = createRoute({ getParentRoute: () => shell, path: 'd/$daemonId/s/$sessionId', component: Route.options.component })
  const router = createRouter({
    routeTree: root.addChildren([shell.addChildren([page])]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemonId}/s/${ID}`] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
  await screen.findByRole('heading', { level: 1, name: 'Plan the launch' }, { timeout: 10_000 })
  return document.querySelector('header[data-component="session header"]') as HTMLElement
}

const zoneOf = (header: HTMLElement) => header.querySelector('[data-component="lead zone"]') as HTMLElement | null
const pane = () => document.querySelector('[data-component="session"]')!

it('the layout hiding the list: the lead zone holds only Show sessions, the meta line after it with the project’s dot', async () => {
  screenIs(...DESKTOP)
  const header = await open('session')
  const zone = zoneOf(header)!
  expect(zone).not.toBeNull()
  expect(
    within(zone)
      .getAllByRole('button')
      .map((b) => b.getAttribute('aria-label')),
  ).toEqual(['Show sessions'])
  expect(within(zone).getByRole('button').className).toMatch(/\bsize-10\b/) // always a touch target there
  expect(pane()).toHaveAttribute('data-lead-zone') // the strips under the header line up with it
  // One title block past the zone: the name, then the meta line parted by "·", the project after its hue's dot.
  const meta = header.querySelector('[data-component="session meta"]')!
  expect(zone.contains(meta)).toBe(false)
  expect(meta.querySelectorAll('[data-separator]')).toHaveLength(2)
  expect(await within(header).findByText('acme/web')).toBeInTheDocument()
  await vi.waitFor(() => expect(meta.querySelector('[data-tag="project"] > span[aria-hidden][data-hue="1"]')).not.toBeNull())
})

it('the panes shown: no lead zone, the title at the header’s padding', async () => {
  screenIs(...DESKTOP)
  const header = await open('full')
  expect(zoneOf(header)).toBeNull()
  expect(pane()).not.toHaveAttribute('data-lead-zone')
  expect(within(header).queryByRole('button', { name: /^Show sessions/ })).toBeNull()
})

it('on a phone: a back chevron in the zone, read aloud in the ⋯ menu, not the header; the controls 40 px', async () => {
  screenIs(PHONE_QUERY, TOUCH_QUERY)
  const header = await open()
  const back = within(zoneOf(header)!).getByRole('button', { name: 'Show sessions' })
  expect(back.querySelector('svg')!.getAttribute('class')).toMatch(/chevron-left/)
  expect(within(header).queryByRole('button', { name: /Read the last reply aloud|Stop reading/ })).toBeNull()
  const more = within(header).getByRole('button', { name: 'More actions' })
  expect(more.className).toMatch(/\bsize-10\b/)
  const segments = within(within(header).getByRole('radiogroup', { name: 'Show' })).getAllByRole('radio')
  // the conversation first, as the pages are laid out
  expect(segments.map((s) => s.querySelector('[aria-label]')?.getAttribute('aria-label'))).toEqual(['Conversation', 'Terminal'])
  for (const s of segments) expect(s.className).toMatch(/\bh-10\b/)
  fireEvent.keyDown(more, { key: 'Enter' })
  expect(within(await screen.findByRole('menu')).getByRole('menuitem', { name: /Read the last reply aloud/ })).toBeInTheDocument()
})

it('a finger on a wider screen: the header’s controls 40 px too, read aloud among them', async () => {
  screenIs(SPLIT_QUERY, TOUCH_QUERY)
  const header = await open('list')
  expect(zoneOf(header)).toBeNull() // the list beside it
  expect(within(header).getByRole('button', { name: 'Read the last reply aloud' }).className).toMatch(/\bsize-10\b/)
  expect(within(header).getByRole('button', { name: 'More actions' }).className).toMatch(/\bsize-10\b/)
  for (const s of within(header).getAllByRole('radio')) expect(s.className).toMatch(/\bh-10\b/)
})

it('a mouse on a narrow screen: the header’s controls 32 px, the zone’s still 40', async () => {
  screenIs(PHONE_QUERY)
  const header = await open()
  expect(within(header).getByRole('button', { name: 'More actions' }).className).toMatch(/\bsize-8\b/)
  for (const s of within(header).getAllByRole('radio')) expect(s.className).toMatch(/\bh-8\b/)
  expect(within(zoneOf(header)!).getByRole('button', { name: 'Show sessions' }).className).toMatch(/\bsize-10\b/)
})

it('a full-screen app: a strip under the header says the earlier output is in the conversation, and shows it', async () => {
  session = { ...session, alt_screen: true }
  screenIs(...DESKTOP)
  const header = await open('session')
  fireEvent.click(within(header).getByRole('radio', { name: 'Terminal' })) // it opens on its conversation: the terminal's strip
  const strip = await screen.findByRole('button', { name: /^Full-screen app: earlier output is in the conversation/ })
  expect(header.contains(strip)).toBe(false)
  expect(within(header).getByRole('radio', { name: 'Terminal' })).toHaveAttribute('aria-checked', 'true')
  fireEvent.click(strip)
  expect(within(header).getByRole('radio', { name: 'Conversation' })).toHaveAttribute('aria-checked', 'true')
})

it('opens on the conversation, the first page; the terminal is the second, as the switch lists them', async () => {
  screenIs(...DESKTOP)
  const header = await open('session')
  expect(within(header).getByRole('radio', { name: 'Conversation' })).toHaveAttribute('aria-checked', 'true') // never chosen
  const pages = await screen.findByRole('region', { name: 'Session views' })
  const first = () => pages.querySelector('[data-current]')
  fireEvent.click(within(header).getByRole('radio', { name: 'Terminal' }))
  await waitFor(() => expect(first()?.querySelector('[data-component="conversation"]')).toBeNull()) // the second page
  expect(first()?.previousElementSibling?.querySelector('[data-component="conversation"]')).not.toBeNull()
  fireEvent.click(within(header).getByRole('radio', { name: 'Conversation' }))
  await waitFor(() => expect(first()?.querySelector('[data-component="conversation"]')).not.toBeNull())
  expect(first()?.previousElementSibling).toBeNull()
})
