/** The demo's connection paths (`GET /v1/connection`): its hub behind Cloudflare. `?paths` (e2e) adds a daemon for
 *  every other badge, at made-up addresses answered here: only their path is asked for, their lists are empty.
 *  `?paths=lost`: the one on Tailscale Funnel answers nothing more once its Funnel is off. */
import {
  cloudflarePath,
  funnelPath,
  LAN_EVERYWHERE,
  lanPath,
  loopbackPath,
  proxyPath,
  tailnet,
  tailscalePath,
  TAILNET_URL,
} from '@/fixtures/connection'
import type { ConnectionPath } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'

const TURNING_MS = 1_500

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

/** The hub's own. */
export const hubConnection = () => json(cloudflarePath())

const NAS = 'nas.tail0001.ts.net'
type Answer = () => ConnectionPath | 'older' | 'silent'

const FIXED: Record<string, { name: string; answer: Answer }> = {
  [`https://${NAS}`]: { name: 'nas', answer: () => tailscalePath({ tailnet: { ...tailnet(false), name: NAS } }) },
  'http://localhost:8731': { name: 'this-laptop', answer: () => loopbackPath() },
  'http://192.168.1.20:8731': { name: 'desk-mini', answer: () => lanPath({ lan: LAN_EVERYWHERE }) },
  'https://mux.acme.example': { name: 'acme-proxy', answer: () => proxyPath() },
  'https://old.acme.example': { name: 'old-box', answer: () => 'older' },
  'https://off.acme.example': { name: 'spare-box', answer: () => 'silent' },
}

/** The daemons `?paths` adds, and what answers for their addresses (null: not one of them). */
export function extraDaemons(knob: string | null) {
  if (knob === null) return { daemons: [] as Daemon[], respond: () => null }
  let turnedOffAt: number | null = null
  const funnel: Answer = () => {
    if (turnedOffAt === null) return funnelPath()
    if (Date.now() - turnedOffAt < TURNING_MS) return funnelPath({ turn_off: { state: 'running', error: null, message: null } })
    return knob === 'lost' ? 'silent' : tailscalePath()
  }
  const places: typeof FIXED = { [TAILNET_URL]: { name: 'acme-vps', answer: funnel }, ...FIXED }
  const daemons = Object.entries(places).map(([url, { name }]): Daemon => ({
    id: `path-${name}`,
    name,
    url,
    token: 'demo',
    streamAuth: 'subprotocol',
  }))
  const respond = (request: Request): Promise<Response> | null => {
    const url = new URL(request.url)
    const place = places[url.origin.replace(/^ws/, 'http')]
    if (!place) return null
    const answer = place.answer()
    if (answer === 'silent') return Promise.reject(new TypeError('Failed to fetch'))
    if (url.pathname === '/v1/connection/funnel/off' && place.answer === funnel) {
      turnedOffAt = Date.now()
      return Promise.resolve(new Response(null, { status: 202 }))
    }
    if (url.pathname === '/v1/connection' && answer !== 'older') return Promise.resolve(json(answer))
    if (url.pathname === '/v1/me') return Promise.resolve(json({ daemon_name: place.name, token_name: 'This browser', version: 'demo' }))
    if (url.pathname === '/v1/sessions' || url.pathname === '/v1/nodes') return Promise.resolve(json([]))
    return Promise.resolve(json({ detail: 'not in the demo' }, 404))
  }
  return { daemons: [...daemons, { id: 'path-new', name: 'new-box', url: 'https://new.acme.example', token: null }], respond }
}
