// What a security incident and event are called: fixed English words and numbers ("1,204" whatever the locale),
// nothing taken from what a request carried. An address is an IP (or `invalid`), shown as it is.
import type { AddressCount, AddressKind, FailureKind, IncidentSummary, SecurityAction, SecurityEvent } from '@/lib/api/types'
import { clock, clockOn } from '@/lib/time'

/** A count, "1,204". */
export const count = (n: number) => n.toLocaleString('en-US')

/** `n` and the word, singular for one ("1 address", "3 addresses"). */
export const counted = (n: number, one: string, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`

/** How many addresses: "3 addresses", "4,096+ addresses" past the count's cap. */
export const addressCount = (s: Pick<IncidentSummary, 'addresses_distinct' | 'addresses_capped'>) =>
  s.addresses_capped ? `${count(s.addresses_distinct)}+ addresses` : counted(s.addresses_distinct, 'address', 'addresses')

const KIND: Record<AddressKind, string> = {
  this_machine: 'this machine',
  private: 'private network',
  tailnet: 'tailnet',
  internet: 'internet',
  invalid: 'not an IP',
}

/** Where an address is and how it is known: "internet", "internet, via proxy", "can't tell: the proxy sent no
 *  client" (a trusted proxy's own address), "not an IP, via proxy". */
export function sourceOf(a: AddressCount): string {
  if (a.unforwarded) return "can't tell: the proxy sent no client"
  const kind = KIND[a.kind] ?? a.kind
  return a.via_proxy ? `${kind}, via proxy` : kind
}

/** The address as shown: an IP, or "invalid address" for a forwarded one that was no IP. */
export const addressText = (a: AddressCount) => (a.address === 'invalid' ? 'invalid address' : a.address)

const FAILURE: Record<FailureKind, string> = {
  device_token: 'Wrong device token',
  pair_code: 'Wrong pairing code',
  waiter_key: 'Wrong pairing request key',
  session_token: 'Wrong session token',
  node_token: 'Wrong computer token',
  other: 'Other refusals',
}
export const failureWords = (kind: FailureKind) => FAILURE[kind] ?? kind

/** The peak: "61 in 10 min at 14:20" (with its day when not today). */
export const peakText = (s: IncidentSummary, now: Date) => `${count(s.peak_10min)} in 10 min at ${clockOn(new Date(s.peak_at), now)}`

/** A Todo row's headline: the last hour while open; the whole of it once ended. */
export function headline(s: IncidentSummary): string {
  if (s.closed_at) return `Ended: ${counted(s.attempts, 'failed sign-in')} from ${addressCount(s)}`
  return `${counted(s.attempts_last_hour, 'failed sign-in')} in the last hour from ${addressCount(s)}`
}

/** A history line: "14:02 · 132 failed sign-ins · 3 addresses". */
export const lineText = (s: IncidentSummary) =>
  `${clock(new Date(s.opened_at))} · ${counted(s.attempts, 'failed sign-in')} · ${addressCount(s)}`

const ACTION: Record<SecurityAction, string> = {
  'security-incident-open': 'Incident opened',
  'security-incident-step': 'Incident grew',
  'security-incident-close': 'Incident ended',
  paired: 'Device paired',
  'pair-code': 'Pairing code made by the command',
  'revoke-device': 'Device revoked',
  asked: 'The command asked',
  allowed: "Allowed the command's request",
  denied: "Denied the command's request",
  'allowed pair request': 'Pair request allowed',
  'hub-joined': 'Joined a hub',
  'hub-left': 'Left the hub',
  'node-joined': 'Computer joined',
  'node-removed': 'Computer removed',
  'direct-token': 'Direct token made',
  'direct-token-revoked': 'Direct token revoked',
}

/** What happened, in fixed words; `asked` adds what the command asked for, as the daemon named it. */
export function actionText(e: SecurityEvent): string {
  const words = ACTION[e.action] ?? e.action
  return e.action === 'asked' && e.asked ? `${words}: ${e.asked}` : words
}

/** The incident's own events: told by its line above, so left out of the events' list. */
export const isIncidentEvent = (e: SecurityEvent) => e.action.startsWith('security-incident-')
