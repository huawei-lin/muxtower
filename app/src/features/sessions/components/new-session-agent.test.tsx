import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { NewSessionDialog } from './new-session-dialog'

it('keeps the selected agent on a soft ground and exposes the choice independently of its artwork', async () => {
  addDaemon()
  server.use(
    http.get(DAEMON_URL + '/v1/me', () => HttpResponse.json({ token_name: 'phone', daemon_name: 'box' })),
    http.get(DAEMON_URL + '/v1/nodes', () => HttpResponse.json([{ name: 'laptop', online: true, runtimes: [] }])),
    http.get(DAEMON_URL + '/v1/runtimes', () =>
      HttpResponse.json([
        { name: 'first', label: 'First', available: true },
        { name: 'second', label: 'Second', available: true },
        { name: 'third', label: 'Third', available: false, binary: 'third' },
      ]),
    ),
  )
  const root = createRootRoute({ component: () => <NewSessionDialog open trigger={<span />} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  render(<RouterProvider router={router} />, { wrapper: wrapper() })
  const agent = within(await screen.findByRole('group', { name: 'Agent' }))
  const first = await agent.findByRole('button', { name: 'First', pressed: true })
  const second = agent.getByRole('button', { name: 'Second', pressed: false })
  expect(agent.getByRole('button', { name: 'Third', pressed: false })).toBeDisabled()
  expect(agent.queryByRole('img')).toBeNull()
  expect(first).toHaveClass('aria-pressed:bg-accent-soft', 'aria-pressed:border-accent')
  expect(first).not.toHaveClass('aria-pressed:bg-accent')
  fireEvent.click(second)
  expect(first).toHaveAttribute('aria-pressed', 'false')
  expect(second).toHaveAttribute('aria-pressed', 'true')
  expect(await screen.findByRole('button', { name: 'laptop' })).toHaveClass('aria-pressed:bg-accent')
})
