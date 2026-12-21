// Security incidents and events as a daemon serves them (`/v1/security/*`, `InboxItem.security`): made up, every
// address from the documentation ranges (203.0.113.0/24, 198.51.100.0/24, 2001:db8::/32), shared by the demo and
// the tests. Times are relative to `now`, so a pinned clock gives the same days every run.
import type { AddressCount, IncidentSummary, SecurityEvent, SecurityIncident } from '@/lib/api/types'

const MIN = 60_000

/** An ISO time `minutes` before `now`. */
const before = (now: number, minutes: number) => new Date(now - minutes * MIN).toISOString()

/** `days` before `now`'s day, at `hour:minute` in this device's zone. */
function dayAt(now: number, days: number, hour: number, minute = 0): number {
  const d = new Date(now)
  d.setDate(d.getDate() - days)
  d.setHours(hour, minute, 0, 0)
  return d.getTime()
}
const iso = (t: number) => new Date(t).toISOString()

/** An address and its count; `from`/`to` are times as numbers. */
function address(ip: string, attempts: number, from: number, to: number, more: Partial<AddressCount> = {}): AddressCount {
  return { address: ip, attempts, first_at: iso(from), last_at: iso(to), kind: 'internet', via_proxy: false, unforwarded: false, ...more }
}

/** The open incident: begun 58 minutes ago, still going (its last attempt a minute ago). */
export function openIncident(now: number): SecurityIncident {
  const from = now - 58 * MIN
  const to = now - 1 * MIN
  return {
    incident_id: 7,
    state: 'open',
    opened_at: iso(from),
    last_at: iso(to),
    closed_at: null,
    attempts: 1204,
    attempts_last_hour: 132,
    peak_10min: 61,
    peak_at: before(now, 40),
    addresses: [
      address('203.0.113.57', 1062, from, to, { via_proxy: true }),
      address('203.0.113.201', 120, from + 5 * MIN, to, { via_proxy: true }),
      address('198.51.100.8', 22, from + 30 * MIN, to - 4 * MIN),
    ],
    addresses_distinct: 3,
    addresses_capped: false,
    other_attempts: 0,
    by_kind: [
      { kind: 'device_token', attempts: 1180 },
      { kind: 'pair_code', attempts: 24 },
    ],
    daemon: null,
  }
}

/** Ended incidents over the last six days, newest first: one from a single address, one of wrong pairing codes
 *  (an IPv6 /64, and a forwarded address that was no IP), one behind a proxy that forwarded no client, and a
 *  big one whose distinct addresses passed the cap. */
export function endedIncidents(now: number): SecurityIncident[] {
  const ended = (from: number, to: number) => ({ opened_at: iso(from), last_at: iso(to), closed_at: iso(to + 60 * MIN) })
  const y = dayAt(now, 1, 3, 11)
  const pairing = dayAt(now, 3, 22, 40)
  const proxy = dayAt(now, 3, 9, 15)
  const flood = dayAt(now, 6, 13, 5)
  const many = Array.from({ length: 64 }, (_, n) => address(`203.0.113.${n + 10}`, 400 - n * 4, flood + n * MIN, flood + 150 * MIN))
  return [
    {
      incident_id: 6, state: 'closed', ...ended(y, y + 84 * MIN), attempts: 48, attempts_last_hour: 0, peak_10min: 29,
      peak_at: iso(y + 9 * MIN), addresses: [address('198.51.100.23', 48, y, y + 84 * MIN)], addresses_distinct: 1,
      addresses_capped: false, other_attempts: 0, by_kind: [{ kind: 'device_token', attempts: 48 }], daemon: null,
    },
    {
      incident_id: 5, state: 'closed', ...ended(pairing, pairing + 78 * MIN), attempts: 17, attempts_last_hour: 0,
      peak_10min: 9, peak_at: iso(pairing + 10 * MIN),
      addresses: [
        address('2001:db8:4f2a:10::/64', 11, pairing, pairing + 78 * MIN),
        address('invalid', 6, pairing + 3 * MIN, pairing + 40 * MIN, { kind: 'invalid', via_proxy: true }),
      ],
      addresses_distinct: 2, addresses_capped: false, other_attempts: 0,
      by_kind: [{ kind: 'pair_code', attempts: 15 }, { kind: 'waiter_key', attempts: 2 }], daemon: null,
    },
    {
      incident_id: 4, state: 'closed', ...ended(proxy, proxy + 25 * MIN), attempts: 26, attempts_last_hour: 0,
      peak_10min: 14, peak_at: iso(proxy + 5 * MIN),
      addresses: [address('127.0.0.1', 26, proxy, proxy + 25 * MIN, { kind: 'this_machine', unforwarded: true })],
      addresses_distinct: 1, addresses_capped: false, other_attempts: 0,
      by_kind: [{ kind: 'session_token', attempts: 20 }, { kind: 'other', attempts: 6 }], daemon: null,
    },
    {
      incident_id: 3, state: 'closed', ...ended(flood, flood + 150 * MIN), attempts: 25310, attempts_last_hour: 0,
      peak_10min: 3900, peak_at: iso(flood + 40 * MIN), addresses: many, addresses_distinct: 4096,
      addresses_capped: true, other_attempts: 9846, by_kind: [{ kind: 'device_token', attempts: 25310 }], daemon: null,
    },
  ] // prettier-ignore
}

/** Every incident, newest first. */
export const securityIncidents = (now: number): SecurityIncident[] => [openIncident(now), ...endedIncidents(now)]

/** An incident as a Todo item carries it (`InboxItem.security`): its first 8 addresses. */
export function summaryOf(incident: SecurityIncident, more: Partial<IncidentSummary> = {}): IncidentSummary {
  const { by_kind: _kinds, ...rest } = incident
  return { ...rest, addresses: incident.addresses.slice(0, 8), ...more }
}

/** An incident that happened on a computer joined to the hub, as the hub's Todo tells it. */
export function nodeIncident(now: number, daemon = 'laptop'): IncidentSummary {
  const from = now - 25 * MIN
  return {
    incident_id: 2, state: 'open', opened_at: iso(from), last_at: before(now, 3), closed_at: null, attempts: 36,
    attempts_last_hour: 36, peak_10min: 22, peak_at: before(now, 15),
    addresses: [address('198.51.100.64', 36, from, now - 3 * MIN)], addresses_distinct: 1, addresses_capped: false,
    other_attempts: 0, daemon,
  } // prettier-ignore
}

/** The daemon's Todo text for an incident (`security/text.py`), for fixtures that need an item's text. */
export function itemText(name: string, s: IncidentSummary): string {
  const n = s.addresses_distinct
  const where = `${s.addresses_capped ? `${n.toLocaleString('en-US')}+` : n.toLocaleString('en-US')} address${n === 1 && !s.addresses_capped ? '' : 'es'}`
  return s.closed_at
    ? `Ended: failed sign-ins on ${name}: ${s.attempts.toLocaleString('en-US')} attempts from ${where}.`
    : `Failed sign-ins on ${name}: ${s.attempts_last_hour.toLocaleString('en-US')} attempts in the last hour from ${where} (${s.attempts.toLocaleString('en-US')} since it began). muxtower blocks nothing; fail2ban or your gate can. See Security history.`
}

/** The security slice of the audit log, newest first: incidents' own events among pairing, revoking, a command's
 *  request allowed, a computer joining. */
export function securityEvents(now: number): SecurityEvent[] {
  let id = 400
  const ev = (at: number, action: SecurityEvent['action'], actor: string, detail: string | null, more: Partial<SecurityEvent> = {}): SecurityEvent => ({
    id: id--, at: iso(at), action, actor, detail, asked: null, incident_id: null, ...more,
  }) // prettier-ignore
  return [
    ev(now - 50 * MIN, 'security-incident-open', 'muxtower', 'incident 7: 10 failed attempts within 10 minutes from 2 addresses', { incident_id: 7 }),
    ev(now - 30 * MIN, 'allowed pair request', 'Phone', 'Work laptop, from a private network'),
    ev(dayAt(now, 1, 18, 4), 'paired', 'Work laptop', 'via pair request'),
    ev(dayAt(now, 1, 4, 35), 'security-incident-close', 'muxtower', 'incident 6: 48 failed attempts from 1 address over 1 h 24 min; peak 29 in 10 minutes', { incident_id: 6 }),
    ev(dayAt(now, 2, 11, 20), 'asked', 'muxtower', 'confirmation 12', { asked: 'pair-code' }),
    ev(dayAt(now, 2, 11, 21), 'allowed', 'Phone', 'confirmation 12'),
    ev(dayAt(now, 2, 11, 22), 'pair-code', 'muxtower', null),
    ev(dayAt(now, 4, 16, 2), 'revoke-device', 'Phone', 'Old tablet'),
    ev(dayAt(now, 5, 10, 30), 'node-joined', 'build-box', null),
    ev(dayAt(now, 5, 10, 29), 'denied', 'Phone', 'confirmation 9'),
  ] // prettier-ignore
}
