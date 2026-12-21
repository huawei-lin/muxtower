import type { Query } from '@tanstack/react-query'
import { expect, it } from 'vitest'
import { endedIncidents, openIncident } from '@/fixtures/security'
import type { SecurityIncident } from '@/lib/api/types'
import { REFRESH_MS, incidentQuery, incidentsQuery, securityEventsQuery } from './use-security'

const daemon = { id: 'd1', url: 'http://daemon.test', token: 'good' }
const NOW = new Date(2026, 11, 21, 15, 0).getTime()
/** What a refetchInterval function is handed: a query holding `data`. */
const holding = (data: unknown) => ({ state: { data } }) as unknown as Query<never, never, never, never>
const pages = (...firstPage: SecurityIncident[]) => ({ pages: [{ incidents: firstPage, next_before: null }], pageParams: [null] })
type Interval = (q: Query<never, never, never, never>) => number | false

it('reads the incidents again every minute only while the newest page holds an open one', () => {
  const every = incidentsQuery(daemon).refetchInterval as unknown as Interval
  expect(every(holding(pages(openIncident(NOW), ...endedIncidents(NOW))))).toBe(REFRESH_MS)
  expect(every(holding(pages(...endedIncidents(NOW))))).toBe(false)
  expect(every(holding(pages()))).toBe(false)
  expect(every(holding(undefined))).toBe(false)
})

it('reads one incident again only while it is open, and the events never on a timer', () => {
  const every = incidentQuery(daemon, 7).refetchInterval as unknown as Interval
  expect(every(holding(openIncident(NOW)))).toBe(REFRESH_MS)
  expect(every(holding(endedIncidents(NOW)[0]))).toBe(false)
  expect(securityEventsQuery(daemon).refetchInterval).toBeUndefined()
})
