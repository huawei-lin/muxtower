import type { BadgeTone } from '@/components/ui/badge'
import type { Judgement, Verdict, Via } from './judge'

export const VERDICT: Record<Verdict, { text: string; badge: BadgeTone; dot: 'ok' | 'warn' | 'error' }> = {
  private: { text: 'Private', badge: 'success', dot: 'ok' },
  unencrypted: { text: 'Not encrypted', badge: 'permission', dot: 'warn' },
  public: { text: 'Public', badge: 'error', dot: 'error' },
  unknown: { text: 'Can’t tell', badge: 'permission', dot: 'warn' },
}

/** A path in a few words, under a daemon's name. */
const VIA: Record<Via, string> = {
  loopback: 'This computer, or a tunnel to it',
  lan: 'Your network',
  direct: 'Direct',
  tailscale: 'Tailscale',
  funnel: 'Tailscale Funnel',
  cloudflare: 'Cloudflare',
  proxy: 'A proxy it does not know',
  unknown: 'Unknown path',
}

export const viaText = (j: Judgement) => VIA[j.via] + (j.reported ? ' (reported by the proxy)' : '')

export type HopTone = 'normal' | 'warning' | 'danger'
export interface Hop {
  /** Which mark it gets (`path-hops.tsx`). */
  mark: Via | 'device' | 'daemon' | 'internet'
  title: string
  sub?: string
  tone?: HopTone
}

const TONE: Record<Verdict, HopTone> = { private: 'normal', unencrypted: 'warning', public: 'danger', unknown: 'warning' }

/** The hop between this device and the daemon that decides the verdict; none on this computer itself. */
function between(j: Judgement): Hop | null {
  const tone = TONE[j.verdict]
  if (j.via === 'loopback') return null
  if (j.via === 'lan' || j.via === 'direct')
    return j.verdict === 'public'
      ? { mark: 'internet', title: 'The internet', sub: 'Not encrypted', tone }
      : { mark: 'lan', title: 'Your network', sub: j.verdict === 'unencrypted' ? 'Not encrypted' : undefined, tone }
  const sub = j.reported ? 'Reported by the proxy' : j.verdict === 'private' ? 'Your tailnet only' : undefined
  return { mark: j.via, title: j.via === 'proxy' ? 'Unknown proxy' : VIA[j.via], sub, tone }
}

/** This device, what is between, the daemon, and the computer joined to it that this row is about. */
export function hops(j: Judgement, daemon: string, node?: string): Hop[] {
  const middle = between(j)
  return [
    { mark: 'device', title: 'This device' },
    ...(middle ? [middle] : []),
    { mark: 'daemon', title: daemon, sub: node ? 'Hub' : 'muxtower' },
    ...(node ? [{ mark: 'daemon', title: node, sub: 'Joined to it' } as const] : []),
  ]
}
