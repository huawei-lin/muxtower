import { expect, it } from 'vitest'
import {
  cloudflarePath,
  funnelPath,
  lanPath,
  loopbackPath,
  proxyPath,
  tailnet,
  tailscalePath,
  TAILNET_NAME,
  TAILNET_URL,
} from '@/fixtures/connection'
import type { ConnectionPath } from '@/lib/api/types'
import { funnelOn, judge, type Judgement } from './judge'

const direct = (more: Partial<ConnectionPath> = {}) => lanPath({ kind: 'direct', listener: 'primary', ...more })

const CASES: [string, string, ConnectionPath | null, Partial<Judgement>][] = [
  // 1. public
  ['Cloudflare, by its headers', 'https://mux.acme.example', cloudflarePath(), { verdict: 'public', via: 'cloudflare', reported: true }],
  ['Funnel, known from Tailscale', TAILNET_URL, funnelPath(), { verdict: 'public', via: 'funnel', reported: false }],
  [
    'Funnel on that port, whatever the headers say',
    TAILNET_URL,
    loopbackPath({ tailnet: tailnet(true) }),
    { verdict: 'public', via: 'funnel', reported: false },
  ],
  ['direct from the internet over http', 'http://203.0.113.5:8731', direct({ reach: 'public' }), { verdict: 'public', via: 'direct' }],
  ['a public path at a loopback address', 'http://localhost:8731', cloudflarePath(), { verdict: 'public' }],
  [
    'a public path of a kind from a newer daemon',
    'https://mux.acme.example',
    cloudflarePath({ kind: 'warp' as never }),
    { verdict: 'public', via: 'unknown' },
  ],
  // 2. the tailnet's https address
  ['tailscale serve, Funnel off', TAILNET_URL, tailscalePath(), { verdict: 'private', via: 'tailscale', reported: false }],
  [
    'the same from a tagged device (no user header)',
    TAILNET_URL,
    proxyPath({ tailnet: tailnet(false) }),
    { verdict: 'private', via: 'tailscale' },
  ],
  ['a port Tailscale does not serve to it', `${TAILNET_URL}:8443`, tailscalePath(), { verdict: 'unknown' }],
  // 3. http inside the tailnet
  [
    'http on its tailnet name',
    `http://${TAILNET_NAME}:8731`,
    direct({ tailnet: tailnet(false) }),
    { verdict: 'private', via: 'tailscale' },
  ],
  ['http on its tailnet IPv4', 'http://100.64.0.10:8731', direct({ tailnet: tailnet(false) }), { verdict: 'private' }],
  ['http on its tailnet IPv6', 'http://[fd7a:115c:a1e0::10]:8731', direct({ tailnet: tailnet(false) }), { verdict: 'private' }],
  // 4. loopback
  ['this computer', 'http://localhost:8731', loopbackPath(), { verdict: 'private', via: 'loopback' }],
  ['this computer over IPv6', 'http://[::1]:8731', loopbackPath(), { verdict: 'private' }],
  ['a loopback address behind a proxy', 'http://127.0.0.1:8080', proxyPath(), { verdict: 'unknown', via: 'proxy' }],
  // before 5: a tailnet address Tailscale does not confirm
  ['a CGNAT address, Tailscale not known', 'http://100.64.0.10:8731', direct(), { verdict: 'unknown' }],
  ['another tailnet name', 'http://other.tail0000.ts.net:8731', direct({ tailnet: tailnet(false) }), { verdict: 'unknown' }],
  ['just outside the CGNAT range', 'http://100.128.0.1:8731', direct(), { verdict: 'unencrypted' }],
  // 5. http
  ['the LAN over http', 'http://192.168.1.20:8731', lanPath(), { verdict: 'unencrypted', via: 'lan' }],
  // 6. the rest
  ['an unknown proxy', 'https://mux.acme.example', proxyPath(), { verdict: 'unknown', via: 'proxy', reported: true }],
  ['https to a daemon that saw a direct connection', 'https://mux.acme.example', direct(), { verdict: 'unknown', via: 'proxy' }],
  ['https through a proxy that adds no header', 'https://mux.acme.example', loopbackPath(), { verdict: 'unknown', via: 'proxy' }],
  ['a kind from a newer daemon', TAILNET_URL, tailscalePath({ kind: 'warp' as never }), { verdict: 'unknown', via: 'unknown' }],
  // a daemon from before it
  ['an older daemon over http', 'http://192.168.1.20:8731', null, { verdict: 'unencrypted' }],
  ['an older daemon over https', 'https://mux.acme.example', null, { verdict: 'unknown' }],
  ['an older daemon on this computer', 'http://localhost:8731', null, { verdict: 'unknown' }],
]

it.each(CASES)('%s', (_, url, path, expected) => {
  expect(judge(url, path)).toMatchObject(expected)
})

// A proxy on that computer passes on a forged Tailscale-User-Login and Host, and the config does serve on the tailnet:
// this device's own address is the proxy's, so nothing says Private.
it('never says Private on a proxy’s word', () => {
  expect(judge('https://mux.acme.example', tailscalePath())).toMatchObject({ verdict: 'unknown', reported: true })
  for (const kind of ['tailscale', 'proxy', 'cloudflare', 'funnel'] as const)
    expect(judge('https://mux.acme.example', tailscalePath({ kind })).verdict).not.toBe('private')
})

it('knows Funnel on from Tailscale’s state, on whatever path this device takes', () => {
  expect(funnelOn(lanPath({ tailnet: tailnet(true) }))).toBe(true)
  expect(funnelOn(lanPath({ tailnet: tailnet(false) }))).toBe(false)
  expect(funnelOn(lanPath())).toBe(false)
  expect(funnelOn(null)).toBe(false)
})
