import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ProjectMenu } from './project-sort'

let enabled = true
let asked = 0
const puts: unknown[] = []
beforeEach(() => {
  enabled = true
  asked = 0
  puts.length = 0
  addDaemon()
  server.use(
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/projects/acme%2Fweb/team-trust`, () => {
      asked += 1
      return HttpResponse.json({ enabled })
    }),
    http.put(`${DAEMON_URL}/v1/projects/acme%2Fweb/team-trust`, async ({ request }) => {
      const body = (await request.json()) as { enabled: boolean }
      puts.push(body)
      enabled = body.enabled
      return HttpResponse.json({ enabled })
    }),
  )
})

it('a project header’s ⋯ turns its team trust off, read only once the menu opens', async () => {
  render(<ProjectMenu label="acme/web" />, { wrapper: wrapper() })
  expect(asked).toBe(0) // a list of projects asks nothing until a menu opens
  fireEvent.keyDown(screen.getByRole('button', { name: 'More for acme/web' }), { key: 'Enter' })
  const item = within(await screen.findByRole('menu')).getByRole('menuitemcheckbox', { name: 'Trust the team’s repository' })
  await waitFor(() => expect(item).toHaveAttribute('aria-checked', 'true'))
  fireEvent.click(item)
  await waitFor(() => expect(puts).toEqual([{ enabled: false }]))
})
