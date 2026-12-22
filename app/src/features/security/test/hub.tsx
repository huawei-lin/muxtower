// A made-up daemon for the security screens' tests (MSW at the HTTP boundary): its incidents and events, served
// newest first in short pages by `before`, and every request it was sent; and a router to render a row's link in.
// Made-up data only (`fixtures/security.ts`).
import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter, useSearch } from '@tanstack/react-router'
import { render } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import type { SecurityEvent, SecurityIncident } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'

function paged<T>(all: T[], id: (t: T) => number, url: URL, size: number) {
  const before = Number(url.searchParams.get('before')) || Infinity
  const below = all.filter((t) => id(t) < before)
  const shown = below.slice(0, size)
  return { shown, next: below.length > size ? id(shown.at(-1)!) : null }
}

/** A daemon with `incidents` and `events`, in pages of `size` (incidents) and twice that (events); `status`
 *  answers every request with it instead (409: the command's token). */
export function fakeSecurity(incidents: SecurityIncident[], events: SecurityEvent[], { size = 2, status = 200 } = {}) {
  const daemon = addDaemon()
  const sent: string[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/security/incidents`, ({ request }) => {
      const url = new URL(request.url)
      sent.push(`${url.pathname}${url.search}`)
      if (status !== 200) return HttpResponse.json({ detail: 'Only a paired device can read the security history.' }, { status })
      const { shown, next } = paged(incidents, (i) => i.incident_id, url, size)
      return HttpResponse.json({ incidents: shown, next_before: next })
    }),
    http.get(`${DAEMON_URL}/v1/security/incidents/:id`, ({ request, params }) => {
      sent.push(new URL(request.url).pathname)
      const found = incidents.find((i) => i.incident_id === Number(params.id))
      return found ? HttpResponse.json(found) : HttpResponse.json({ detail: 'no such incident' }, { status: 404 })
    }),
    http.get(`${DAEMON_URL}/v1/security/events`, ({ request }) => {
      const url = new URL(request.url)
      sent.push(`${url.pathname}${url.search}`)
      if (status !== 200) return HttpResponse.json({ detail: 'Only a paired device can read the security history.' }, { status })
      const { shown, next } = paged(events, (e) => e.id, url, size * 2)
      return HttpResponse.json({ events: shown, next_before: next })
    }),
  )
  return { daemon, sent }
}

/** Renders `element` at `/`, in a router that also has the security history's address, which says what it was
 *  opened with ("history of incident 7"). */
export function renderInRouter(element: ReactNode) {
  const root = createRootRoute({ component: () => <Outlet /> })
  const home = createRoute({ getParentRoute: () => root, path: '/', component: () => <>{element}</> })
  const history = createRoute({
    getParentRoute: () => root,
    path: '/settings/$category/$page',
    validateSearch: (s: Record<string, unknown>) => ({ incident: Number(s.incident) }),
    component: function History() {
      return <p>history of incident {useSearch({ strict: false }).incident}</p>
    },
  })
  const router = createRouter({ routeTree: root.addChildren([home, history]), history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return router
}
