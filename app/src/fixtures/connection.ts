// How a device reaches a daemon, as the daemon answers it (`GET /v1/connection`): made up (documentation addresses, a
// tailnet that does not exist), shared by the demo and the tests.
import type { ConnectionPath, ConnectionStep } from '@/lib/api/types'

export const TAILNET_NAME = 'build-box.tail0000.ts.net'
export const TAILNET_URL = `https://${TAILNET_NAME}`

const CLOUDFLARE_STEPS: ConnectionStep[] = [
  { text: 'In Cloudflare, remove the public hostname that points at muxtower.', command: null },
  { text: 'Or stop the tunnel on the computer where it runs. Anything else it serves stops too.', command: null },
]
const PROXY_STEPS: ConnectionStep[] = [
  { text: 'Find the proxy that serves this address, and check whether the internet reaches it.', command: null },
  { text: 'If it does, remove its route to muxtower, or let only your own network use it.', command: null },
]
export const FUNNEL_STEPS: ConnectionStep[] = [
  { text: 'On the computer muxtower runs on, see what Funnel serves.', command: 'tailscale funnel status' },
  { text: 'Otherwise turn off port 443. Everything on it goes, on your tailnet too.', command: 'tailscale funnel --https=443 off' },
  { text: 'Then serve muxtower on your tailnet only.', command: 'muxtower expose tailscale' },
]

const path = (fields: Partial<ConnectionPath>): ConnectionPath => ({
  kind: 'loopback',
  reach: 'local',
  reported: false,
  listener: 'primary',
  client: '127.0.0.1',
  detail: 'From the computer muxtower runs on, or through a tunnel that ends there.',
  steps: [],
  funnel_steps: [],
  tailnet: null,
  funnel_url: null,
  turn_off: { state: 'idle', error: null, message: null },
  ...fields,
})

export const tailnet = (funnel: boolean) => ({
  name: TAILNET_NAME,
  addresses: ['100.64.0.10', 'fd7a:115c:a1e0::10'],
  ports: [{ port: 443, funnel }],
})

export const loopbackPath = (more: Partial<ConnectionPath> = {}) => path(more)

/** LAN mode on, on every network. */
export const LAN_EVERYWHERE: NonNullable<ConnectionPath['lan']> = {
  mode: 'every',
  detail: "LAN: every network this machine joins. On Wi-Fi you don't control, others could read your token and control your sessions.",
  steps: [{ text: 'Limit it to one network:', command: 'muxtower expose lan --this-network' }],
}

export const lanPath = (more: Partial<ConnectionPath> = {}) =>
  path({
    kind: 'lan',
    reach: 'network',
    listener: 'lan',
    client: '192.168.1.24',
    detail: "Straight to muxtower's listener on your network.",
    ...more,
  })

export const cloudflarePath = (more: Partial<ConnectionPath> = {}) =>
  path({
    kind: 'cloudflare',
    reach: 'public',
    reported: true,
    client: '203.0.113.24',
    detail:
      'Through Cloudflare, at a public hostname: anyone on the internet can reach it. muxtower cannot close this path, and cannot see a sign-in gate in front of it (Cloudflare Access, a Worker).',
    steps: CLOUDFLARE_STEPS,
    ...more,
  })

export const proxyPath = (more: Partial<ConnectionPath> = {}) =>
  path({
    kind: 'proxy',
    reach: 'unknown',
    reported: true,
    client: '203.0.113.24',
    detail: 'Through a proxy muxtower does not know: it cannot tell whether the internet reaches it.',
    steps: PROXY_STEPS,
    ...more,
  })

/** Through Tailscale's own proxy, Funnel off: private at the tailnet's https address. */
export const tailscalePath = (more: Partial<ConnectionPath> = {}) =>
  path({
    kind: 'tailscale',
    reach: 'unknown',
    reported: true,
    client: '100.64.0.24',
    detail: 'Through a proxy that says it is Tailscale.',
    steps: PROXY_STEPS,
    tailnet: tailnet(false),
    ...more,
  })

/** Through Tailscale Funnel, which this daemon can turn off itself. */
export const funnelPath = (more: Partial<ConnectionPath> = {}) =>
  path({
    kind: 'funnel',
    reach: 'public',
    client: '203.0.113.24',
    detail: 'Through Tailscale Funnel: anyone on the internet can reach its sign-in.',
    steps: FUNNEL_STEPS,
    funnel_steps: FUNNEL_STEPS,
    tailnet: tailnet(true),
    funnel_url: TAILNET_URL,
    ...more,
  })
