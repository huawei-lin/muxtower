import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, expect, it, vi } from 'vitest'
import type { UpdateAvailable, UpdateNotice, UpdateRun, UpdateState } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { openRun } from '../api/use-update-notice'
import { HubUpdate, checkedAt, runWords } from './hub-update'

const NOW = new Date('2026-12-14T12:00:00Z')

afterEach(() => vi.useRealTimers())

const available = (over: Partial<UpdateAvailable> = {}): UpdateAvailable => ({
  latest: '0.1.331',
  can_install: true,
  cannot_install: null,
  commands: ['pipx upgrade muxtower'],
  changes_url: 'https://pypi.org/project/muxtower/#history',
  ...over,
})

const run = (over: Partial<UpdateRun> = {}): UpdateRun => ({
  id: 'r1',
  version: '0.1.331',
  from_version: '0.1.330',
  state: 'fetching',
  started_at: NOW.toISOString(),
  finished_at: null,
  error: null,
  rolled_back: false,
  by: 'phone',
  ...over,
})

function serve(state: Partial<UpdateState>, installed?: (version: string) => void) {
  server.use(
    http.get(`${DAEMON_URL}/v1/update`, () => HttpResponse.json({ enabled: true, notice: null, available: null, run: null, ...state })),
    http.post(`${DAEMON_URL}/v1/update/install`, async ({ request }) => {
      const { version } = (await request.json()) as { version: string }
      installed?.(version)
      return HttpResponse.json(run({ version }), { status: 202 })
    }),
  )
}

function show() {
  const daemon = addDaemon()
  render(<HubUpdate daemonId={daemon.id} />, { wrapper: wrapper() })
}

it('a newer release the hub can install: a button, a confirmation, then the run in progress', async () => {
  const asked: string[] = []
  serve({ available: available() }, (v) => asked.push(v))
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Update to 0.1.331' }))
  const dialog = screen.getByRole('alertdialog', { name: 'Update the hub to 0.1.331?' })
  expect(dialog.textContent).toContain('Sessions keep running')
  serve({ available: available(), run: run() }, (v) => asked.push(v))
  fireEvent.click(screen.getByRole('button', { name: /^Update/ }))
  await waitFor(() => expect(asked).toEqual(['0.1.331']))
  expect(await screen.findByRole('status', { name: 'Hub update' })).toHaveTextContent('Downloading 0.1.331…')
  expect(screen.queryByRole('alertdialog')).toBeNull()
})

it('cancelling the confirmation installs nothing', async () => {
  const asked: string[] = []
  serve({ available: available() }, (v) => asked.push(v))
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Update to 0.1.331' }))
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(asked).toEqual([])
})

it('where the hub cannot install it: why, and the commands, no button', async () => {
  serve({ available: available({ can_install: false, cannot_install: 'muxtower runs in a container here: rebuild the image' }) })
  show()
  expect(await screen.findByText('muxtower runs in a container here: rebuild the image')).toBeInTheDocument()
  expect(screen.getByText('pipx upgrade muxtower')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Update to/ })).toBeNull()
})

it('an important release says why', async () => {
  const notice = { important: { version: '0.1.331', reason: 'security' } } as UpdateNotice
  serve({ available: available(), notice })
  show()
  expect(await screen.findByText(/Important \(security\): muxtower 0.1.331 is available/)).toBeInTheDocument()
})

it('while the hub restarts it keeps saying so, even when it does not answer', async () => {
  serve({ available: available(), run: run({ state: 'restarting' }) })
  show()
  expect(await screen.findByRole('status', { name: 'Hub update' })).toHaveTextContent('Restarting on 0.1.331…')
  expect(screen.queryByRole('button', { name: /Update to/ })).toBeNull()
})

it('done: says so', async () => {
  serve({ run: run({ state: 'done', finished_at: NOW.toISOString() }) })
  show()
  expect(await screen.findByText('Updated to 0.1.331')).toBeInTheDocument()
})

it('failed: why, that the version was kept, the commands, and a new try only after a minute', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  const failed = run({ state: 'failed', finished_at: NOW.toISOString(), error: 'downloading failed: no network', rolled_back: true })
  serve({ available: available(), run: failed })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The update to 0.1.331 failed; your version was kept: downloading failed: no network',
  )
  expect(screen.getByRole('button', { name: 'Try again' })).toBeDisabled()
  expect(screen.getByText('pipx upgrade muxtower')).toBeInTheDocument()
})

it('which runs are still open, and their words', () => {
  expect(openRun(null)).toBe(false)
  expect(['fetching', 'installing', 'verifying', 'restarting'].every((s) => openRun(run({ state: s as UpdateRun['state'] })))).toBe(true)
  expect(openRun(run({ state: 'done' })) || openRun(run({ state: 'failed' }))).toBe(false)
  expect(runWords(run({ state: 'verifying' }))).toBe('Checking 0.1.331…')
})

// --- When the hub last looked, and "Check for updates" -----------------------------------------------------

const AT = NOW.toISOString()
const HOUR_AGO = new Date(NOW.getTime() - 60 * 60_000 - 1).toISOString()

/** The hub: GET as `state`, and a check answering `checked` (counted). */
function hub(state: Partial<UpdateState>, checked: Partial<UpdateState>) {
  const checks = { count: 0 }
  const base = { enabled: true, notice: null, available: null, run: null }
  server.use(
    http.get(`${DAEMON_URL}/v1/update`, () => HttpResponse.json({ ...base, ...state })),
    http.post(`${DAEMON_URL}/v1/update/check`, () => {
      checks.count += 1
      return HttpResponse.json({ ...base, ...checked })
    }),
  )
  return checks
}

it('says when it was last checked: the time today, the date before', () => {
  expect(checkedAt(AT, NOW.getTime())).toMatch(/^\d\d:\d\d$/)
  expect(checkedAt(new Date(NOW.getTime() - 3 * 86_400_000).toISOString(), NOW.getTime())).toMatch(/^[A-Z][a-z]{2} \d{1,2}, \d\d:\d\d$/)
})

it('up to date: says when it checked, and nothing is asked while that is under an hour old', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  const checks = hub({ asked_at: AT, answered_at: AT, stale: false }, {})
  show()
  expect(await screen.findByText(`Up to date (checked ${checkedAt(AT, NOW.getTime())})`)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Check for updates' })).toBeEnabled()
  expect(checks.count).toBe(0)
})

it('a look PyPI did not answer says so', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  hub({ asked_at: AT, answered_at: HOUR_AGO, stale: false }, {})
  show()
  expect(await screen.findByText(`Could not reach PyPI (tried ${checkedAt(AT, NOW.getTime())})`)).toBeInTheDocument()
})

it('"Check for updates": the hub looks now, and a newer release shows its button at once', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  const checks = hub({ asked_at: AT, answered_at: AT, stale: false }, { asked_at: AT, answered_at: AT, available: available() })
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Check for updates' }))
  expect(await screen.findByRole('button', { name: 'Update to 0.1.331' })).toBeInTheDocument()
  expect(checks.count).toBe(1)
  expect(screen.queryByText(/^Up to date/)).toBeNull()
})

it('nothing seeded: opened with a look over an hour old, it looks at once, and the update button appears', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  // The hub's last look was before the release came out; nothing in this test says a release exists until it looks.
  const checks = hub({ asked_at: HOUR_AGO, answered_at: HOUR_AGO, stale: true }, { asked_at: AT, answered_at: AT, available: available() })
  show()
  expect(await screen.findByRole('button', { name: 'Update to 0.1.331' })).toBeInTheDocument()
  expect(checks.count).toBe(1)
})

it('a hub that does not look for updates (a node, or turned off): no check, no line', async () => {
  const checks = hub({ enabled: false, stale: false }, {})
  show()
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Check for updates' })).toBeNull())
  expect(checks.count).toBe(0)
})
