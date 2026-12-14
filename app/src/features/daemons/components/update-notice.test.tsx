import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import type { UpdateNotice } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { SettingsEntry } from './settings-entry'
import { UpdateNoticeLine } from './update-notice'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, replace: _, ...props }: { children: ReactNode; replace?: boolean }) => (
    <a href="#daemons" {...props}>
      {children}
    </a>
  ),
}))

const notice = (over: Partial<UpdateNotice> = {}): UpdateNotice => ({
  latest: '0.1.229',
  installed: '0.1.201',
  latest_released_at: '2026-12-01T06:37:46Z',
  installed_released_at: '2026-11-10T08:00:00Z',
  important: null,
  install: 'pipx',
  commands: ['pipx upgrade muxtower'],
  changes_url: 'https://pypi.org/project/muxtower/#history',
  ...over,
})

function serve(state: { enabled: boolean; notice: UpdateNotice | null }, dismissed?: () => void) {
  server.use(
    http.get(`${DAEMON_URL}/v1/update`, () => HttpResponse.json(state)),
    http.post(`${DAEMON_URL}/v1/update/dismiss`, () => {
      dismissed?.()
      return HttpResponse.json({ enabled: true, notice: null })
    }),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
  )
}

it('a quiet line: the latest, the installed, and how to update with the exact command and what changed', async () => {
  serve({ enabled: true, notice: notice() })
  const daemon = addDaemon()
  render(<UpdateNoticeLine daemonId={daemon.id} />, { wrapper: wrapper() })
  const line = await screen.findByRole('status', { name: 'muxtower update' })
  expect(line.textContent).toContain('0.1.229 is available · you have 0.1.201 · how to update')
  expect(screen.queryByText('pipx upgrade muxtower')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'how to update' }))
  expect(screen.getByText('pipx upgrade muxtower')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Copy pipx upgrade muxtower' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'What changed' })).toHaveAttribute('href', 'https://pypi.org/project/muxtower/#history')
  expect(line.textContent).toContain('[hub] update')
})

it('an important release says why; an unknown install lists each way', async () => {
  const commands = ['pipx upgrade muxtower', 'uv tool upgrade muxtower', 'pip install --upgrade muxtower']
  serve({ enabled: true, notice: notice({ important: { version: '0.1.229', reason: 'security' }, install: 'unknown', commands }) })
  const daemon = addDaemon()
  render(<UpdateNoticeLine daemonId={daemon.id} />, { wrapper: wrapper() })
  const line = await screen.findByRole('status', { name: 'muxtower update' })
  expect(line.textContent).toContain('Important (security): 0.1.229 is available')
  fireEvent.click(screen.getByRole('button', { name: 'how to update' }))
  for (const c of commands) expect(screen.getByText(c)).toBeInTheDocument()
})

it('nothing to say, or a daemon too old to know: no line', async () => {
  serve({ enabled: true, notice: null })
  const daemon = addDaemon()
  const { container } = render(<UpdateNoticeLine daemonId={daemon.id} />, { wrapper: wrapper() })
  await new Promise((r) => setTimeout(r, 50))
  expect(container.textContent).toBe('')
  server.use(http.get(`${DAEMON_URL}/v1/update`, () => new HttpResponse(null, { status: 404 })))
  const older = render(<UpdateNoticeLine daemonId={daemon.id} />, { wrapper: wrapper() })
  await new Promise((r) => setTimeout(r, 50))
  expect(older.container.textContent).toBe('')
})

it('× hides it, on the daemon (for every device)', async () => {
  const dismissed = vi.fn()
  serve({ enabled: true, notice: notice() }, dismissed)
  const daemon = addDaemon()
  render(<UpdateNoticeLine daemonId={daemon.id} />, { wrapper: wrapper() })
  fireEvent.click(await screen.findByRole('button', { name: 'Hide for 7 days' }))
  await waitFor(() => expect(screen.queryByRole('status', { name: 'muxtower update' })).toBeNull())
  expect(dismissed).toHaveBeenCalledOnce()
})

it('the Settings entry carries a small quiet dot while a notice shows, and none without', async () => {
  serve({ enabled: true, notice: notice() })
  addDaemon()
  const shown = render(<SettingsEntry replace={false} />, { wrapper: wrapper() })
  const link = shown.getByRole('link', { name: /Settings/ })
  await waitFor(() => expect(link).toHaveAttribute('title', 'box: muxtower 0.1.229 is available'))
  const dot = link.querySelector('span[aria-hidden]')!
  expect(dot.className).toContain('size-2')
  expect(dot.className).toContain('bg-fg-muted/50')
  shown.unmount()

  serve({ enabled: true, notice: null })
  addDaemon()
  const quiet = render(<SettingsEntry replace={false} />, { wrapper: wrapper() })
  await new Promise((r) => setTimeout(r, 50))
  expect(quiet.getByRole('link', { name: /Settings/ }).querySelector('span[aria-hidden]')).toBeNull()
  expect(quiet.getByRole('link', { name: /Settings/ })).not.toHaveAttribute('title')
})
