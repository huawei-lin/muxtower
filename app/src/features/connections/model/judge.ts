import type { ConnectionPath } from '@/lib/api/types'

/** What a row's badge says of this device's path to a daemon. */
export type Verdict = 'private' | 'unencrypted' | 'public' | 'unknown'

/** What stands between this device and the daemon; `unknown`: a kind this app does not know, or an older daemon. */
export type Via = ConnectionPath['kind'] | 'unknown'

export interface Judgement {
  verdict: Verdict
  via: Via
  /** It rests on a proxy's headers alone, which anyone could have written. */
  reported: boolean
  /** Said instead of the daemon's own words: what this device's address and Tailscale's state add to them. */
  note?: string
}

const KINDS: Record<ConnectionPath['kind'], true> = {
  loopback: true,
  lan: true,
  direct: true,
  tailscale: true,
  funnel: true,
  cloudflare: true,
  proxy: true,
}

/** An address as this device uses it: its host without IPv6's brackets or a name's last dot, and its port. */
function parts(url: string) {
  const { protocol, hostname, port } = new URL(url)
  const https = protocol === 'https:'
  return { https, host: hostname.replace(/^\[|\]$/g, '').replace(/\.$/, ''), port: port ? Number(port) : https ? 443 : 80 }
}

const isLoopback = (host: string) => host === 'localhost' || host === '::1' || /^127\.\d+\.\d+\.\d+$/.test(host)

/** Tailscale's ranges and names. 100.64.0.0/10 is also what internet providers use, so this proves nothing. */
function inTailnetRange(host: string) {
  const v4 = /^100\.(\d+)\.\d+\.\d+$/.exec(host)
  return (v4 !== null && Number(v4[1]) >= 64 && Number(v4[1]) < 128) || host.startsWith('fd7a:115c:a1e0:') || host.endsWith('.ts.net')
}

/**
 * How private this device's path to a daemon is: from the address this device uses and the daemon's answer
 * (`GET /v1/connection`; null: a daemon from before it). First match wins (`docs/design.md` › How a device
 * reaches it). A header can only make a path look more public: Private always rests on this device's own address
 * together with Tailscale's own state or the socket, never on what a proxy says.
 */
export function judge(url: string, path: ConnectionPath | null): Judgement {
  const { https, host, port } = parts(url)
  const plain = !https && !isLoopback(host)
  if (!path) return { verdict: plain ? 'unencrypted' : 'unknown', via: 'unknown', reported: false }
  const via: Via = path.kind in KINDS ? path.kind : 'unknown'
  const own = path.tailnet?.name.toLowerCase() === host
  const served = https && own ? path.tailnet?.ports.find((p) => p.port === port) : undefined

  if (path.reach === 'public' || served?.funnel) {
    const reported = path.reported && !served?.funnel
    if (path.reach === 'public') return { verdict: 'public', via, reported }
    const note = 'Through Tailscale, with Funnel on: anyone on the internet can reach its sign-in.'
    return { verdict: 'public', via: 'funnel', reported, note }
  }
  if (via !== 'unknown') {
    if (served)
      return { verdict: 'private', via: 'tailscale', reported: false, note: 'Through Tailscale: only your tailnet reaches this address.' }
    if (!https && (own || path.tailnet?.addresses.includes(host)))
      return { verdict: 'private', via: 'tailscale', reported: false, note: 'Encrypted by Tailscale (http inside the tailnet).' }
    if (isLoopback(host) && via === 'loopback') return { verdict: 'private', via, reported: false }
  }
  // The daemon speaks plain http, and only this very computer reaches its loopback: an address that does not fit what
  // the daemon saw goes through something that adds no header.
  const hidden = (via === 'loopback' && !isLoopback(host)) || (https && (via === 'lan' || via === 'direct'))
  const through = hidden
    ? { via: 'proxy' as const, note: 'Something in between passes this address on to muxtower, and does not say what it is.' }
    : { via }
  if (inTailnetRange(host)) {
    const note = 'This looks like a tailnet address, but Tailscale on that computer did not confirm it.'
    return { ...through, verdict: 'unknown', reported: path.reported, note }
  }
  return { ...through, verdict: via !== 'unknown' && plain ? 'unencrypted' : 'unknown', reported: path.reported }
}

/** Whether this device's address is plain http over a network: said beside a public path too. */
export const isPlain = (url: string) => {
  const { https, host } = parts(url)
  return !https && !isLoopback(host)
}

/** Whether Tailscale Funnel has the daemon on the internet, on whatever path this device takes itself. */
export const funnelOn = (path: ConnectionPath | null | undefined) => path?.tailnet?.ports.some((p) => p.funnel) ?? false

/** Two addresses with the same origin: the one this device uses is the one being closed. */
export const sameOrigin = (a: string, b: string) => new URL(a).origin === new URL(b).origin
