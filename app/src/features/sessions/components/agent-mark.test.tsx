import { render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { AgentMark } from './agent-mark'

const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M12 2 22 12 12 22 2 12Z"/></svg>'

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => 'blob:http://app.example/mark')
})

it('names the agent, unless its name is written beside it', () => {
  const { container } = render(
    <>
      <AgentMark agent="Codex" />
      <AgentMark agent="Claude Code" decorative />
    </>,
    { wrapper: wrapper() },
  )
  expect(screen.getByRole('img', { name: 'Codex' })).toHaveAttribute('title', 'Codex')
  expect(screen.queryByRole('img', { name: 'Claude Code' })).toBeNull()
  expect(container.querySelectorAll('svg')).toHaveLength(2) // no mark: the generic one
})

it("draws its runtime's mark as a mask in the same box, never the SVG's markup, asked once for every row", async () => {
  const daemon = addDaemon()
  const asked: string[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/runtimes/icons/:id`, ({ params }) => {
      asked.push(String(params.id))
      return new HttpResponse(SVG, { headers: { 'Content-Type': 'image/svg+xml' } })
    }),
  )
  const mark = { daemonId: daemon.id, id: 'abc' }
  const { container } = render(
    <>
      <AgentMark agent="Claude Code" mark={mark} />
      <AgentMark agent="Claude Code" mark={mark} decorative />
    </>,
    { wrapper: wrapper() },
  )
  await waitFor(() => expect(container.querySelectorAll('[data-mask-icon]')).toHaveLength(2))
  const box = screen.getByRole('img', { name: 'Claude Code' })
  expect(box).toHaveClass('size-3.5', 'shrink-0')
  expect(box.firstElementChild).toHaveClass('size-full')
  expect(container.querySelector('svg, img')).toBeNull()
  expect(asked).toEqual(['abc'])
})

it('shows the generic mark when its mark cannot be had', async () => {
  const daemon = addDaemon()
  server.use(http.get(`${DAEMON_URL}/v1/runtimes/icons/:id`, () => HttpResponse.json({ detail: 'no' }, { status: 404 })))
  const { container } = render(<AgentMark agent="Codex" mark={{ daemonId: daemon.id, id: 'gone' }} />, { wrapper: wrapper() })
  await waitFor(() => expect(container.querySelector('svg')).not.toBeNull(), { timeout: 5_000 }) // after its one retry
  expect(container.querySelector('[data-mask-icon]')).toBeNull()
})

it('asks an older hub only once as new marks scroll into view', async () => {
  const { id: daemonId } = addDaemon()
  let requests = 0
  server.use(
    http.get(DAEMON_URL + '/v1/runtimes/marks', () => {
      requests++
      return HttpResponse.json({}, { status: 404 })
    }),
    http.get(DAEMON_URL + '/v1/runtimes/icons/:id', () => new HttpResponse(SVG, { headers: { 'Content-Type': 'image/svg+xml' } })),
  )
  const row = (index: number) => <AgentMark key={index} agent="Example" mark={{ daemonId, id: String(index), runtime: 'sample' }} />
  const { container, rerender } = render(row(0), { wrapper: wrapper() })
  for (let i = 0; i < 12; i++) {
    rerender(row(i))
    await waitFor(() => expect(container.querySelector('[data-mask-icon]')).not.toBeNull())
  }
  expect(requests).toBe(1)
})

it.each(['color', 'mask', 'legacy', undefined] as const)('draws a %s vendor logo at tile and compact sizes', async (presentation) => {
  const { id: daemonId } = addDaemon()
  const mark = { daemonId, id: 'base', runtime: 'sample' }
  const asked: string[] = []
  server.use(
    http.get(DAEMON_URL + '/v1/runtimes/marks', () =>
      HttpResponse.json({ enabled: true, logos: { sample: { shape: 'base', icon: 'brand', presentation } } }),
    ),
    http.get(DAEMON_URL + '/v1/runtimes/icons/:id', ({ params }) => {
      asked.push(String(params.id))
      return new HttpResponse(SVG, { headers: { 'Content-Type': 'image/svg+xml' } })
    }),
  )
  render(
    <>
      <AgentMark agent="Tile" mark={mark} tile />
      <AgentMark agent="Details" mark={mark} />
      <AgentMark agent="Sidebar" mark={mark} className="size-4" />
    </>,
    { wrapper: wrapper() },
  )
  const tile = screen.getByRole('img', { name: 'Tile' })
  await waitFor(() => expect(tile).toHaveClass('size-5.5'))
  const details = screen.getByRole('img', { name: 'Details' })
  const sidebar = screen.getByRole('img', { name: 'Sidebar' })
  expect(details).toHaveClass('size-3.5')
  expect(sidebar).toHaveClass('size-4')
  for (const box of [tile, details, sidebar]) {
    expect(box.querySelector('svg')).toBeNull()
    if (presentation === 'mask') {
      expect(box.querySelector('img')).toBeNull()
      expect(box.querySelector('[data-mask-icon]')).toHaveClass('bg-current')
    } else {
      const image = box.querySelector('img')
      expect(image).toHaveClass('size-full', 'object-contain')
      if (presentation === 'color') expect(image).not.toHaveClass('bg-logo')
      else expect(image).toHaveClass('bg-logo')
    }
  }
  expect(asked.filter((id) => id === 'brand')).toHaveLength(1)
})

it('keeps a custom shape small when another shape has a vendor logo', async () => {
  const { id: daemonId } = addDaemon()
  server.use(
    http.get(DAEMON_URL + '/v1/runtimes/marks', () =>
      HttpResponse.json({ enabled: true, logos: { sample: { shape: 'base', icon: 'brand', presentation: 'color' } } }),
    ),
    http.get(DAEMON_URL + '/v1/runtimes/icons/:id', () => new HttpResponse(SVG, { headers: { 'Content-Type': 'image/svg+xml' } })),
  )
  render(<AgentMark agent="Custom" mark={{ daemonId, id: 'custom', runtime: 'sample' }} tile />, { wrapper: wrapper() })
  const box = screen.getByRole('img', { name: 'Custom' })
  await waitFor(() => expect(box.querySelector('[data-mask-icon]')).not.toBeNull())
  expect(box).toHaveClass('size-4')
})
