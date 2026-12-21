import { useEffect, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { Disclosure } from '@/components/ui/disclosure'
import { ink, look } from '@/components/ui/intents'
import { QueryState } from '@/components/query-state'
import type { SecurityEvent, SecurityIncident, SecurityIncidents } from '@/lib/api/types'
import type { DaemonConnection } from '@/lib/api/client'
import { cn } from '@/lib/cn'
import { ago, clock, clockOn } from '@/lib/time'
import { useNow } from '@/lib/use-now'
import { useIncident, useIncidents, useSecurityEvents } from '../api/use-security'
import { byDay } from '../model/days'
import { actionText, addressText, count, counted, failureWords, isIncidentEvent, lineText, peakText, sourceOf } from '../model/words'

type Reader = DaemonConnection & { id: string }

/** "Show older": the next page, while there is one. */
function Older({ more, loading, next, what }: { more: boolean; loading: boolean; next: () => void; what: string }) {
  if (!more) return null
  return (
    <Button variant="ghost" size="sm" className="self-start" disabled={loading} onClick={next}>
      {loading ? 'Loading…' : `Show older ${what}`}
    </Button>
  )
}

/** An incident opened in place: opened, peak, closed, the attempts by kind, every address kept (copyable). */
function IncidentDetails({ incident: i, now }: { incident: SecurityIncident; now: Date }) {
  const closed = i.closed_at
    ? `${clockOn(new Date(i.closed_at), now)}, after 60 min quiet`
    : `not yet · last attempt ${ago(i.last_at, now.getTime()) === 'now' ? 'just now' : `${ago(i.last_at, now.getTime())} ago`}`
  return (
    <div className="flex flex-col gap-3 pb-3">
      <DetailList>
        <DetailItem label="Opened">{clockOn(new Date(i.opened_at), now)}</DetailItem>
        <DetailItem label="Peak">{peakText(i, now)}</DetailItem>
        <DetailItem label="Closed">{closed}</DetailItem>
        <DetailItem label="Attempts">{count(i.attempts)}</DetailItem>
        {i.by_kind.map((k) => (
          <DetailItem key={k.kind} label={failureWords(k.kind)}>
            {count(k.attempts)}
          </DetailItem>
        ))}
      </DetailList>
      <section aria-label="Addresses" className="flex flex-col gap-1.5">
        <h4 className={ink.eyebrow}>
          {i.addresses_capped ? `Addresses: over ${count(i.addresses_distinct)}` : counted(i.addresses_distinct, 'address', 'addresses')}
          {i.addresses.length < i.addresses_distinct ? `, the first ${count(i.addresses.length)} kept` : ''}
        </h4>
        <DetailList>
          {i.addresses.map((a) => (
            <DetailItem key={a.address} label={sourceOf(a)} code copy={a.address} copyLabel={`Copy ${addressText(a)}`}>
              {addressText(a)} × {count(a.attempts)}
            </DetailItem>
          ))}
          {i.other_attempts > 0 ? (
            <DetailItem label="Others">{counted(i.other_attempts, 'attempt')} from addresses not kept</DetailItem>
          ) : null}
        </DetailList>
      </section>
    </div>
  )
}

/** The loaded pages' incidents, with `linked` (one read on its own) in its place by id, newest first, once. */
function withLinked(pages: SecurityIncidents[], linked: SecurityIncident | undefined): SecurityIncident[] {
  const all = pages.flatMap((p) => p.incidents)
  if (!linked || all.some((i) => i.incident_id === linked.incident_id)) return all
  return [...all, linked].sort((a, b) => b.incident_id - a.incident_id)
}

/** Incidents by day, a line each, opening in place; `open` the one opened (a Todo row's link names it). */
function Incidents({ daemon, now, first }: { daemon: Reader; now: Date; first?: number }) {
  const query = useIncidents(daemon)
  // The incident the address names, when no loaded page holds it (an older, ended one): read on its own.
  const loaded = query.data !== undefined
  const onPage = loaded && query.data.pages.some((p) => p.incidents.some((i) => i.incident_id === first))
  const linked = useIncident(daemon, first, loaded && !onPage).data
  // The line opened by hand; until then, the one the address names.
  const [picked, setOpen] = useState<number | null | undefined>(undefined)
  const open = picked === undefined ? (first ?? null) : picked
  // Landed on with an incident named: brought into view once its line is drawn (the DOM's, so an effect).
  const landed = useRef(false)
  const drawn = onPage || linked !== undefined
  useEffect(() => {
    if (landed.current || !drawn || first === undefined) return
    landed.current = true
    document.getElementById(`incident-${first}`)?.scrollIntoView?.({ block: 'start' })
  }, [drawn, first])
  return (
    <section aria-labelledby="security-incidents" className="flex flex-col gap-3">
      <h2 id="security-incidents" className={ink.label}>
        Incidents
      </h2>
      <QueryState
        query={query}
        isEmpty={(d) => !d.pages.some((p) => p.incidents.length)}
        empty={<p className={ink.hint}>No incident in the last 90 days.</p>}
      >
        {(data) => (
          <>
            {byDay(withLinked(data.pages, linked), (i) => i.opened_at, now).map((day) => (
              <section key={day.label} aria-label={day.label} className="flex flex-col gap-1.5">
                <h3 data-day className={cn(ink.eyebrow, 'px-1')}>
                  {day.label}
                </h3>
                <div className={cn(look.list, 'flex flex-col px-3')}>
                  {day.items.map((i) => (
                    <Disclosure
                      key={i.incident_id}
                      id={`incident-${i.incident_id}`}
                      level={3}
                      title={lineText(i)}
                      open={open === i.incident_id}
                      still={first === i.incident_id}
                      onOpenChange={(o) => setOpen(o ? i.incident_id : null)}
                      aside={i.state === 'open' ? <Badge tone="error">Open</Badge> : null}
                    >
                      <IncidentDetails incident={i} now={now} />
                    </Disclosure>
                  ))}
                </div>
              </section>
            ))}
            <Older more={query.hasNextPage} loading={query.isFetchingNextPage} next={() => void query.fetchNextPage()} what="incidents" />
          </>
        )}
      </QueryState>
    </section>
  )
}

/** One event: its time, what happened in fixed words, who did it, and the daemon's detail as plain text (it may
 *  hold names a device or a computer chose: never markup, never a link). */
function EventLine({ event: e }: { event: SecurityEvent }) {
  return (
    <li className="flex min-w-0 flex-col gap-0.5 py-2" data-event={e.id}>
      <span className="flex min-w-0 flex-wrap gap-x-2">
        <span className={cn(ink.meta, ink.count)}>{clock(new Date(e.at))}</span>
        <span className={ink.normal}>{actionText(e)}</span>
        <span className={cn(ink.meta, 'break-all')}>by {e.actor}</span>
      </span>
      {e.detail ? <span className={cn(ink.meta, 'break-words')}>{e.detail}</span> : null}
    </li>
  )
}

/** Pairing, devices revoked, computers joined, the command's requests: by day, a line each. */
function Events({ daemon, now }: { daemon: Reader; now: Date }) {
  const query = useSecurityEvents(daemon)
  return (
    <section aria-labelledby="security-events" className="flex flex-col gap-3">
      <h2 id="security-events" className={ink.label}>
        Pairing and devices
      </h2>
      <QueryState query={query}>
        {(data) => {
          const events = data.pages.flatMap((p) => p.events).filter((e) => !isIncidentEvent(e))
          return (
            <>
              {events.length ? (
                byDay(events, (e) => e.at, now).map((day) => (
                  <section key={day.label} aria-label={`Events ${day.label}`} className="flex flex-col gap-1.5">
                    <h3 className={cn(ink.eyebrow, 'px-1')}>{day.label}</h3>
                    <ul className={cn(look.list, 'flex flex-col px-3')}>
                      {day.items.map((e) => (
                        <EventLine key={e.id} event={e} />
                      ))}
                    </ul>
                  </section>
                ))
              ) : query.hasNextPage ? null : (
                <p className={ink.hint}>Nothing yet.</p>
              )}
              <Older more={query.hasNextPage} loading={query.isFetchingNextPage} next={() => void query.fetchNextPage()} what="events" />
            </>
          )
        }}
      </QueryState>
    </section>
  )
}

/**
 * Settings › Security › History: one daemon's incidents, by day, a line each that opens in place; then its
 * security events (pairing, devices revoked, computers joined, the command's requests). Each paged by `before`.
 * `incident` opens that one (a Todo row's History).
 */
export function SecurityHistory({ daemon, incident }: { daemon: Reader; incident?: number }) {
  const now = new Date(useNow(60_000))
  return (
    <div className="flex flex-col gap-4">
      <p className={ink.hint}>
        An incident opens after 10 failed sign-ins or wrong pairing codes within 10 minutes, and ends after 60 minutes without one. muxtower
        blocks nothing: fail2ban or a gate in front of it can.
      </p>
      <Incidents daemon={daemon} now={now} first={incident} />
      <Events daemon={daemon} now={now} />
    </div>
  )
}
