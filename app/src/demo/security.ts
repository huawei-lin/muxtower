/** The demo's security history (`/v1/security/incidents`, `/incidents/{id}`, `/events`): made-up incidents over
 *  the last six days, the open one the Todo list shows, and the pairing events around them; newest first, paged by
 *  `before` in short pages, so "Show older" has something to show. */
import { securityEvents, securityIncidents } from '@/fixtures/security'

const INCIDENTS_PAGE = 3
const EVENTS_PAGE = 6

const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })

/** Newest first, ids below `before`, at most `limit`; and the next page's `before`. */
function page<T>(all: T[], id: (t: T) => number, url: URL, size: number) {
  const before = Number(url.searchParams.get('before')) || Infinity
  const limit = Number(url.searchParams.get('limit')) || size
  const below = all.filter((t) => id(t) < before)
  const shown = below.slice(0, limit)
  return { shown, next: below.length > limit ? id(shown.at(-1)!) : null }
}

/** The answer to a security request, or null when `pathname` is none. Times are as of the visit's start. */
export function securityRoute(method: string, pathname: string, url: URL, now: number): Response | null {
  if (method !== 'GET' || !pathname.startsWith('/v1/security/')) return null
  if (pathname === '/v1/security/incidents') {
    const { shown, next } = page(securityIncidents(now), (i) => i.incident_id, url, INCIDENTS_PAGE)
    return json({ incidents: shown, next_before: next })
  }
  const one = /^\/v1\/security\/incidents\/(\d+)$/.exec(pathname)
  if (one) {
    const found = securityIncidents(now).find((i) => i.incident_id === Number(one[1]))
    return found ? json(found) : json({ detail: `no security incident ${one[1]}` }, 404)
  }
  if (pathname === '/v1/security/events') {
    const { shown, next } = page(securityEvents(now), (e) => e.id, url, EVENTS_PAGE)
    return json({ events: shown, next_before: next })
  }
  return null
}
