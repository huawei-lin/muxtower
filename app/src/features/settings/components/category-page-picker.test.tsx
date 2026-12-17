import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import type { MachineSettings, SettingView } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { APP_LAYOUT } from '../model/app-layout'
import { CategoryPage } from './category-page'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  Link: ({ children }: { children?: ReactNode }) => <a href="#link">{children}</a>,
}))

const view = (key: string, over: Partial<SettingView>) =>
  ({ key, label: key, help: '', section: 'S', group: 'sessions.restart', kind: 'choice', applies: 'now', value: null, default: null,
    source: 'default', pending: false, choices: [], hub_only: false, more: false, hidden: false, switch_off: null, switch_on: null, ...over,
  }) as SettingView // prettier-ignore

const settingsOf = (machine: string, mode: string, pending = false): MachineSettings => ({
  machine,
  layout: APP_LAYOUT,
  settings: [
    view('recovery.mode', {
      label: 'Interrupted sessions',
      help: 'Listed to start again',
      choices: ['ask', 'auto', 'off'],
      value: mode,
      pending,
    }),
    view('archive.days', { label: 'Keep archived for', group: 'sessions.archive', kind: 'number', value: 7, more: true }),
    view('fresh.message', { label: 'Fresh start message', group: 'sessions.restart', kind: 'text', value: 'hi', hub_only: true }),
  ],
})

let sent: { node: string | null; values: unknown }[]
function hub(nodes: { name: string; online: boolean }[]) {
  sent = []
  server.use(
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json(nodes.map((n) => ({ ...n, version: '0.1.0', sessions: 0 })))),
    http.get(`${DAEMON_URL}/v1/settings`, ({ request }) => {
      const node = new URL(request.url).searchParams.get('node')
      return HttpResponse.json(node ? settingsOf(node, 'off', true) : settingsOf('build-box', 'ask'))
    }),
    http.patch(`${DAEMON_URL}/v1/settings`, async ({ request }) => {
      const node = new URL(request.url).searchParams.get('node')
      sent.push({ node, values: ((await request.json()) as { values: unknown }).values })
      return HttpResponse.json(node ? settingsOf(node, 'off') : settingsOf('build-box', 'ask'))
    }),
  )
  return addDaemon()
}

beforeEach(() => navigate.mockClear())

const draw = (props: { focus?: string; on?: string } = {}) =>
  render(<CategoryPage category="sessions" {...props} />, { wrapper: wrapper() })

it('no picker with one machine', async () => {
  hub([])
  draw()
  expect(await screen.findByRole('radiogroup', { name: 'Interrupted sessions' })).toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: 'Machine' })).toBeNull()
})

it('a picker atop each group with per-machine rows, a node offline not to be picked; picking moves the page', async () => {
  const daemon = hub([
    { name: 'mac', online: true },
    { name: 'old', online: false },
  ])
  draw()
  const pickers = await screen.findAllByRole('combobox', { name: 'Machine' })
  expect(pickers).toHaveLength(2) // After a restart, Archive
  await waitFor(() => expect(within(pickers[0]).getAllByRole('option')).toHaveLength(3))
  expect(within(pickers[0]).getByRole('option', { name: 'old (offline)' })).toBeDisabled()
  fireEvent.change(pickers[0], { target: { value: `${daemon.id}\nmac` } })
  expect(navigate).toHaveBeenCalledWith(
    expect.objectContaining({ to: '/settings/$category', params: { category: 'sessions' }, search: { on: 'mac' } }),
  )
})

it("on a node: its own rows and changes, the hub-only ones the hub's; the restart line names it", async () => {
  hub([{ name: 'mac', online: true }])
  draw({ on: 'mac' })
  const mode = await screen.findByRole('radiogroup', { name: 'Interrupted sessions' })
  expect(within(mode).getByRole('radio', { name: 'off' })).toBeChecked() // the node's value
  expect(screen.getByText(/applies when muxtower restarts on mac/)).toBeInTheDocument()
  fireEvent.click(within(mode).getByRole('radio', { name: 'auto' }))
  const fresh = screen.getByRole('textbox', { name: 'Fresh start message' })
  fireEvent.change(fresh, { target: { value: 'hello' } })
  fireEvent.blur(fresh)
  await waitFor(() =>
    expect(sent).toEqual([
      { node: 'mac', values: { 'recovery.mode': 'auto' } },
      { node: null, values: { 'fresh.message': 'hello' } },
    ]),
  )
})

it('a search landing on a row under More: More opened, the row ringed, its control focused; the address drops it', async () => {
  hub([])
  draw({ focus: 'archive.days' })
  const row = await waitFor(() => {
    const found = document.querySelector('[data-setting="archive.days"]')
    expect(found).not.toBeNull()
    return found as HTMLElement
  })
  expect(screen.getByRole('button', { name: /More: Keep archived for/ })).toHaveAttribute('aria-expanded', 'true')
  await waitFor(() => expect(row).toHaveAttribute('data-focused'))
  expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Keep archived for' }))
  expect(navigate).toHaveBeenCalledWith({ to: '/settings/$category', params: { category: 'sessions' }, search: {}, replace: true })
})
