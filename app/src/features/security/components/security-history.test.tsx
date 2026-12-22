import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { securityEvents, securityIncidents } from '@/fixtures/security'
import type { SecurityEvent } from '@/lib/api/types'
import { wrapper } from '@/test/render'
import { fakeSecurity } from '../test/hub'
import { SecurityHistory } from './security-history'

// 15:00 on a Monday, this device's zone: the fixtures' days are relative to it.
const NOW = new Date(2026, 11, 21, 15, 0).getTime()

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
})
afterEach(() => vi.useRealTimers())

const show = (daemon: ReturnType<typeof fakeSecurity>['daemon'], incident?: number) =>
  render(<SecurityHistory daemon={daemon} incident={incident} />, { wrapper: wrapper() })
const incidents = () => screen.getByRole('region', { name: 'Incidents' })
const days = (region: HTMLElement) => [...region.querySelectorAll('[data-day]')].map((h) => h.textContent)

it('puts the incidents under their days, a line each, and pages back by before', async () => {
  const { daemon, sent } = fakeSecurity(securityIncidents(NOW), [])
  show(daemon)
  expect(await screen.findByRole('button', { name: '14:02 · 1,204 failed sign-ins · 3 addresses' })).toBeInTheDocument()
  expect(within(incidents()).getByText('Open')).toBeInTheDocument()
  expect(days(incidents())).toEqual(['Today', 'Yesterday'])
  fireEvent.click(screen.getByRole('button', { name: 'Show older incidents' }))
  expect(await screen.findByRole('button', { name: '22:40 · 17 failed sign-ins · 2 addresses' })).toBeInTheDocument()
  // Two lines on one day stay under one heading.
  expect(days(incidents())).toEqual(['Today', 'Yesterday', 'Fri, Dec 18'])
  expect(within(screen.getByRole('region', { name: 'Fri, Dec 18' })).getAllByRole('button')).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: 'Show older incidents' }))
  expect(await screen.findByRole('button', { name: '13:05 · 25,310 failed sign-ins · 4,096+ addresses' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Show older incidents' })).toBeNull()
  expect(sent.filter((s) => s.startsWith('/v1/security/incidents'))).toEqual([
    '/v1/security/incidents',
    '/v1/security/incidents?before=6',
    '/v1/security/incidents?before=4',
  ])
})

it('opens a line in place to its opened, peak, closed, attempts by kind and every address, each copyable', async () => {
  const { daemon } = fakeSecurity(securityIncidents(NOW), [])
  show(daemon)
  const line = await screen.findByRole('button', { name: '03:11 · 48 failed sign-ins · 1 address' })
  expect(line).toHaveAttribute('aria-expanded', 'false')
  fireEvent.click(line)
  expect(line).toHaveAttribute('aria-expanded', 'true')
  const open = await screen.findByText('Yesterday 05:35, after 60 min quiet')
  const details = open.closest('section')!
  expect(within(details).getByText('Yesterday 03:11')).toBeInTheDocument()
  expect(within(details).getByText('29 in 10 min at Yesterday 03:20')).toBeInTheDocument()
  expect(within(details).getByText('Wrong device token')).toBeInTheDocument()
  expect(within(details).getByText('198.51.100.23 × 48')).toBeInTheDocument()
  expect(within(details).getByRole('button', { name: 'Copy 198.51.100.23' })).toBeInTheDocument()
})

it('opens the incident it was asked for (a Todo row’s History), the open one as counted now', async () => {
  const { daemon } = fakeSecurity(securityIncidents(NOW), [])
  show(daemon, 7)
  const line = await screen.findByRole('button', { name: '14:02 · 1,204 failed sign-ins · 3 addresses' })
  expect(line).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('not yet · last attempt 1m ago')).toBeInTheDocument()
  expect(screen.getByText('Wrong pairing code')).toBeInTheDocument()
  for (const ip of ['203.0.113.57', '203.0.113.201', '198.51.100.8'])
    expect(screen.getByRole('button', { name: `Copy ${ip}` })).toBeInTheDocument()
})

it('opens an older incident a Todo row names that no loaded page holds, read on its own, and lists it once', async () => {
  const { daemon, sent } = fakeSecurity(securityIncidents(NOW), [])
  show(daemon, 3)
  const line = await screen.findByRole('button', { name: '13:05 · 25,310 failed sign-ins · 4,096+ addresses' })
  expect(line).toHaveAttribute('aria-expanded', 'true')
  expect(days(incidents())).toEqual(['Today', 'Yesterday', 'Tue, Dec 15'])
  expect(sent).toEqual(['/v1/security/incidents', '/v1/security/events', '/v1/security/incidents/3'])
  fireEvent.click(screen.getByRole('button', { name: 'Show older incidents' }))
  await screen.findByRole('button', { name: '22:40 · 17 failed sign-ins · 2 addresses' })
  fireEvent.click(screen.getByRole('button', { name: 'Show older incidents' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Show older incidents' })).toBeNull())
  expect(screen.getAllByRole('button', { name: /25,310 failed sign-ins/ })).toHaveLength(1)
  expect(days(incidents())).toEqual(['Today', 'Yesterday', 'Fri, Dec 18', 'Tue, Dec 15'])
})

it('says how many addresses a capped incident had, and the attempts from those not kept', async () => {
  const { daemon } = fakeSecurity(securityIncidents(NOW).slice(-1), [])
  show(daemon)
  fireEvent.click(await screen.findByRole('button', { name: /25,310 failed sign-ins/ }))
  expect(await screen.findByText('Addresses: over 4,096, the first 64 kept')).toBeInTheDocument()
  expect(screen.getByText('9,846 attempts from addresses not kept')).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^Copy 203\.0\.113\./ })).toHaveLength(64)
})

it('lists the events by day as plain text, leaves out the incidents’ own, and pages back', async () => {
  const { daemon, sent } = fakeSecurity([], securityEvents(NOW), { size: 3 })
  show(daemon)
  const events = await screen.findByRole('region', { name: 'Pairing and devices' })
  expect(await within(events).findByText('Pair request allowed')).toBeInTheDocument()
  expect(within(events).queryByText('Incident opened')).toBeNull()
  expect(within(events).getByText('The command asked: pair-code')).toBeInTheDocument()
  fireEvent.click(within(events).getByRole('button', { name: 'Show older events' }))
  expect(await within(events).findByText('Computer joined')).toBeInTheDocument()
  expect(sent).toContain('/v1/security/events?before=395')
  expect(screen.getByText('No incident in the last 90 days.')).toBeInTheDocument()
})

it('shows an event’s detail as text, never as markup', async () => {
  const hostile: SecurityEvent = {
    id: 9, at: new Date(NOW - 5 * 60_000).toISOString(), action: 'paired', actor: '<b>Phone</b>',
    detail: '<img src=x onerror="alert(1)"><a href="https://example.com">tap</a>', asked: null, incident_id: null,
  } // prettier-ignore
  const { daemon } = fakeSecurity([], [hostile])
  const { container } = show(daemon)
  expect(await screen.findByText('<img src=x onerror="alert(1)"><a href="https://example.com">tap</a>')).toBeInTheDocument()
  expect(screen.getByText('by <b>Phone</b>')).toBeInTheDocument()
  expect(container.querySelector('img, a, b')).toBeNull()
})

it('says why when the daemon refuses (the command’s token gets 409)', async () => {
  const { daemon } = fakeSecurity([], [], { status: 409 })
  show(daemon)
  await waitFor(() => expect(screen.getAllByText('Only a paired device can read the security history.')).toHaveLength(2))
})

it('reads each resource through its one queryOptions factory', () => {
  const sources = ['./security-history.tsx', './security-row.tsx', './security-history-panel.tsx', '../api/use-security.ts'].map((p) =>
    readFileSync(new URL(p, import.meta.url), 'utf8'),
  )
  const all = sources.join('\n')
  expect(all.match(/daemonKey\([^)]*'incidents'/g)).toHaveLength(1)
  expect(all.match(/daemonKey\([^)]*'events'/g)).toHaveLength(1)
  expect(all.match(/GET\('\/v1\/security\/incidents'/g)).toHaveLength(1)
  expect(all.match(/GET\('\/v1\/security\/events'/g)).toHaveLength(1)
  expect(all.match(/daemonKey\([^)]*'incident',/g)).toHaveLength(1)
  expect(all.match(/GET\('\/v1\/security\/incidents\/\{incident_id\}'/g)).toHaveLength(1)
})
