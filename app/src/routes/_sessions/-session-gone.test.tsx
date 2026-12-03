import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

// The real page, under the ids the app's route tree gives it.
function openSession(daemonId: string, sessionId: string) {
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions' })
  const page = createRoute({ getParentRoute: () => layout, path: 'd/$daemonId/s/$sessionId', component: Route.options.component })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page])]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemonId}/s/${sessionId}`] }),
  })
  const Wrapper = wrapper()
  return render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
}

it('a session its hub no longer lists: says so and where to look, and nothing else', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])))
  const { container } = openSession(addDaemon().id, 'gone')
  expect(await screen.findByText('This session is not here any more', {}, { timeout: 10_000 })).toBeVisible()
  expect(screen.getByText('It ended, or was archived.')).toBeVisible()
  expect(container.textContent).not.toContain('//')
})
