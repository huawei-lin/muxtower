import type { components } from '@/lib/api/schema'
import type { PairRequestCreated, PairRequestStatus, PairRequestView, PairSourceKind } from '@/lib/api/types'
import { DEMO_DAEMON } from './scenes/session'
import type { World } from './world'

/** Pairing by request in the demo (`docs/design.md` › Pairing): made-up requests waiting at the demo's hub, one
 *  per source kind, for the phone's Approve a device (type a short code below), and the request an unpaired
 *  demo (`?unpaired`) makes and waits on, which `window.muxtowerAllowPairing()` allows. Nothing leaves the page. */

type Claimed = components['schemas']['ClaimResult']
type PairCode = components['schemas']['PairCode']

const CAUTIONS: Partial<Record<PairSourceKind, string>> = {
  this_machine: 'Made on the computer muxtower runs on: an agent there could have made it. Allow only if you are at that computer.',
  internet: 'This device is on the internet, not on your network.',
}

/** The waiting requests a reader can find: short code → who asked, from where. */
export const DEMO_PAIR_REQUESTS: Array<{ short: string; device: string; source: string; kind: PairSourceKind; match: string }> = [
  { short: 'M4VS-9HQD', device: 'Car Chrome', source: '192.168.1.42', kind: 'private', match: '4827' },
  { short: 'HB4N-7WTE', device: 'Build box Firefox', source: '127.0.0.1', kind: 'this_machine', match: '3196' },
  { short: 'TQ9R-5MZC', device: 'Lab tablet', source: '100.101.102.103', kind: 'tailnet', match: '6051' },
  { short: 'X2PD-8KVA', device: 'Car Chrome', source: '203.0.113.57', kind: 'internet', match: '7342' },
]

/** What the unpaired demo's own request shows. */
export const DEMO_WAITING = { short: 'K7QM-3XRP', match: '4827' }

type Kept = PairRequestView & { short: string; secret: string; waiter: string; targets?: PairRequestStatus['targets'] }

const KEPT = new WeakMap<World, Map<string, Kept>>()
const MINUTES_5 = 5 * 60_000
const normal = (code: string) => code.toUpperCase().replace(/[^A-Z0-9]/g, '')

function kept(world: World): Map<string, Kept> {
  let found = KEPT.get(world)
  if (!found) {
    const asked = Date.now() - 20_000
    found = new Map(
      DEMO_PAIR_REQUESTS.map((r, i) => [
        `demo-request-${i}`,
        {
          id: `demo-request-${i}`,
          device_name: r.device,
          match_code: r.match,
          source: r.source,
          source_kind: r.kind,
          caution: CAUTIONS[r.kind] ?? null,
          state: 'pending',
          created_at: new Date(asked).toISOString(),
          expires_at: new Date(asked + MINUTES_5).toISOString(),
          short: r.short,
          secret: `demo-approve-secret-${i}`,
          waiter: `demo-waiter-key-${i}`,
        },
      ]),
    )
    KEPT.set(world, found)
  }
  return found
}

const json = (data: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json', ...headers } })
const refuse = (status: number, detail: string) => json({ detail }, status)
const viewOf = ({ short: _s, secret: _a, waiter: _w, targets: _t, ...view }: Kept): PairRequestView => view

/** `window.muxtowerAllowPairing()`: the phone allows the unpaired demo's request (its own daemon only). */
export function allowWaiting(world: World) {
  for (const r of kept(world).values())
    if (r.short === DEMO_WAITING.short && r.state === 'pending') {
      r.state = 'allowed'
      r.targets = [{ url: null, name: DEMO_DAEMON.name, code: 'DEMO-CLAIM' }]
    }
}

export function pairRoute(world: World, method: string, pathname: string, body: Record<string, unknown>): Response | null {
  if (method !== 'POST') return null
  const requests = kept(world)
  switch (pathname) {
    case '/v1/pair/requests': {
      const id = `demo-request-own-${requests.size}`
      const now = Date.now()
      const made: Kept = {
        id, device_name: String(body.device_name ?? 'This browser'), match_code: DEMO_WAITING.match, source: '192.168.1.42',
        source_kind: 'private', caution: null, state: 'pending', created_at: new Date(now).toISOString(),
        expires_at: new Date(now + MINUTES_5).toISOString(), short: DEMO_WAITING.short, secret: `demo-approve-${id}`, waiter: `demo-waiter-${id}`,
      } // prettier-ignore
      requests.set(id, made)
      const created: PairRequestCreated = {
        id, approve_secret: made.secret, waiter_key: made.waiter, short_code: made.short, match_code: made.match_code, expires_at: made.expires_at,
      } // prettier-ignore
      return json(created, 201)
    }
    case '/v1/pair/requests/status': {
      const found = requests.get(String(body.id))
      if (!found) return refuse(404, 'no such pairing request (it expired): make a new one')
      if (found.waiter !== body.waiter_key) return refuse(401, 'wrong key for this pairing request')
      const status: PairRequestStatus = {
        state: found.state, expires_at: found.expires_at, match_code: found.match_code, device_name: found.device_name, targets: found.targets ?? null,
      } // prettier-ignore
      if (found.state === 'denied') requests.delete(found.id)
      return json(status)
    }
    case '/v1/pair/requests/find': {
      const wanted = typeof body.short_code === 'string' ? normal(body.short_code) : null
      const found = [...requests.values()].find((r) =>
        wanted ? normal(r.short) === wanted : r.id === body.id && r.secret === body.approve_secret,
      )
      if (!found || found.state !== 'pending' || Date.parse(found.expires_at) <= Date.now())
        return refuse(404, 'no pairing request waits with that code here')
      return json(viewOf(found))
    }
    case '/v1/pair/requests/allow':
    case '/v1/pair/requests/deny': {
      const found = requests.get(String(body.id))
      if (!found) return refuse(404, 'no such pairing request (it expired)')
      if (found.state !== 'pending') return refuse(409, `this pairing request was ${found.state} already`)
      found.state = pathname.endsWith('allow') ? 'allowed' : 'denied'
      return json(viewOf(found))
    }
    case '/v1/pair/codes': {
      const code: PairCode = { code: 'DEMO-CODE', expires_at: new Date(Date.now() + MINUTES_5).toISOString() }
      return json(code, 201)
    }
    case '/v1/pair/claim': {
      const claimed: Claimed = {
        token: 'demo-token',
        daemon_name: DEMO_DAEMON.name,
        device_name: String(body.device_name ?? 'This browser'),
      }
      return json(claimed)
    }
  }
  return null
}
