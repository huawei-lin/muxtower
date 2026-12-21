import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import { AgentMark } from '@/features/sessions/components/agent-mark'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { VendorMarksPanel } from './vendor-marks'

it('switches only matching shapes, preserving custom node marks and showing a partial failure', async () => {
  const daemonId = addDaemon().id
  URL.createObjectURL = vi.fn(() => 'blob:mark')
  server.use(
    http.put(DAEMON_URL + '/v1/runtimes/marks', async ({ request }) => {
      const { enabled } = (await request.json()) as { enabled: boolean }
      return HttpResponse.json({
        enabled,
        unavailable: ['Other'],
        logos: enabled ? { sample: { shape: 'base', icon: 'colour' } } : {},
        error: enabled ? 'Could not download logos for Example.' : null,
      })
    }),
    http.get(
      DAEMON_URL + '/v1/runtimes/icons/:id',
      () =>
        new HttpResponse('<svg xmlns="http://www.w3.org/2000/svg"><circle r="2"/></svg>', { headers: { 'Content-Type': 'image/svg+xml' } }),
    ),
  )
  const { container } = render(
    <>
      <VendorMarksPanel daemonId={daemonId} />
      {['base', 'custom'].map((id) => (
        <AgentMark key={id} agent={id} mark={{ daemonId, id, runtime: 'sample' }} />
      ))}
    </>,
    { wrapper: wrapper() },
  )
  const toggle = await screen.findByRole('switch', { name: 'Use vendor logos' })
  expect(toggle).not.toBeChecked()
  expect(screen.queryByRole('button', { name: 'Download missing logos' })).toBeNull()
  fireEvent.click(toggle)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not download logos for Example.')
  expect(screen.getByText('No logo available for Other.')).toBeVisible()
  await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(1))
  expect(screen.getByTitle('custom').querySelector('[data-mask-icon]')).not.toBeNull()
  expect(container.querySelector('svg')).toBeNull()
  fireEvent.click(toggle)
  await waitFor(() => expect(container.querySelectorAll('[data-mask-icon]')).toHaveLength(2))
})

it('fills missing logos on an enabled hub in one explicit request and updates mounted marks', async () => {
  const daemonId = addDaemon().id
  const original = { enabled: true, unavailable: [], logos: {}, error: 'Previous download failed.' }
  const requests: unknown[] = []
  let finish!: () => void
  const pending = new Promise<void>((resolve) => {
    finish = resolve
  })
  URL.createObjectURL = vi.fn(() => 'blob:mark')
  server.use(
    http.get(DAEMON_URL + '/v1/runtimes/marks', () => HttpResponse.json(original)),
    http.put(DAEMON_URL + '/v1/runtimes/marks', async ({ request }) => {
      requests.push(await request.json())
      await pending
      return HttpResponse.json({ ...original, logos: { sample: { shape: 'base', icon: 'colour' } }, error: null })
    }),
    http.get(
      DAEMON_URL + '/v1/runtimes/icons/:id',
      () => new HttpResponse('<svg xmlns="http://www.w3.org/2000/svg"/>', { headers: { 'Content-Type': 'image/svg+xml' } }),
    ),
  )
  const { container } = render(
    <>
      <VendorMarksPanel daemonId={daemonId} />
      <AgentMark agent="Example" mark={{ daemonId, id: 'base', runtime: 'sample' }} />
    </>,
    { wrapper: wrapper() },
  )
  const toggle = await screen.findByRole('switch', { name: 'Use vendor logos' })
  expect(toggle).toBeChecked()
  expect(screen.getByRole('alert')).toHaveTextContent(original.error)
  // A failed download says so once: no second line about nothing being downloaded.
  expect(screen.queryByText(/No logos downloaded yet/)).toBeNull()
  expect(requests).toEqual([])
  const fetchMissing = screen.getByRole('button', { name: 'Download missing logos' })
  fireEvent.click(fetchMissing)
  await waitFor(() => expect(requests).toEqual([{ enabled: true }]))
  expect(toggle).toBeDisabled()
  expect(fetchMissing).toBeDisabled()
  expect(screen.getByRole('status')).toHaveTextContent('Downloading')
  finish()
  await waitFor(() => expect(container.querySelector('img')).not.toBeNull())
  expect(toggle).toBeChecked()
  expect(toggle).toBeEnabled()
  expect(screen.getByRole('status')).toHaveTextContent('Logo check complete.')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(requests).toEqual([{ enabled: true }])
})

it('shows a never-chosen hub as on with nothing downloaded, and asks the hub for nothing until told to', async () => {
  const daemonId = addDaemon().id
  const puts: unknown[] = []
  const icons: string[] = []
  server.use(
    // A hub's answer when its owner never chose: on, no logo downloaded yet.
    http.get(DAEMON_URL + '/v1/runtimes/marks', () => HttpResponse.json({ enabled: true, unavailable: [], logos: {}, error: null })),
    http.put(DAEMON_URL + '/v1/runtimes/marks', async ({ request }) => {
      puts.push(await request.json())
      return HttpResponse.json({ enabled: false, unavailable: [], logos: {}, error: null })
    }),
    http.get(DAEMON_URL + '/v1/runtimes/icons/:id', ({ params }) => {
      icons.push(String(params.id))
      return new HttpResponse('<svg xmlns="http://www.w3.org/2000/svg"/>', { headers: { 'Content-Type': 'image/svg+xml' } })
    }),
  )
  URL.createObjectURL = vi.fn(() => 'blob:mark')
  const { container } = render(
    <>
      <VendorMarksPanel daemonId={daemonId} />
      <AgentMark agent="Example" mark={{ daemonId, id: 'base', runtime: 'sample' }} />
    </>,
    { wrapper: wrapper() },
  )
  const toggle = await screen.findByRole('switch', { name: 'Use vendor logos' })
  expect(toggle).toBeChecked()
  expect(screen.getByText(/No logos downloaded yet/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Download missing logos' })).toBeEnabled()
  // The shape stays: no logo to put in its place.
  await waitFor(() => expect(container.querySelector('[data-mask-icon]')).not.toBeNull())
  expect(container.querySelector('img')).toBeNull()
  expect(icons).toEqual(['base'])
  expect(puts).toEqual([])
  // Turning it off is a saved choice, sent once.
  fireEvent.click(toggle)
  await waitFor(() => expect(toggle).not.toBeChecked())
  expect(puts).toEqual([{ enabled: false }])
  expect(screen.queryByText(/No logos downloaded yet/)).toBeNull()
})
