import { infiniteQueryOptions, queryOptions, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { SecurityEvents, SecurityIncident, SecurityIncidents } from '@/lib/api/types'
import type { DaemonConnection } from '@/lib/api/client'
import { daemonKey } from '@/lib/query'

/** A daemon to read from: its id (the query's key) and how to reach it. */
type Reader = DaemonConnection & { id: string }

/** How often an open incident is read again: its counts move every minute. */
export const REFRESH_MS = 60_000

/** How often a history with no open incident is read again: a new one may have begun. */
export const IDLE_REFRESH_MS = 5 * 60_000

/**
 * One daemon's security incidents, newest first, a page at a time (`before`: the `next_before` of the last page).
 * The one factory for this resource: every hook and prefetch of it uses this. Read again every minute while
 * the newest page holds an open incident, else every 5 minutes, so a history left open comes to show a new one
 * (a refetch reads every loaded page). A device's token only: the
 * command's gets 409, which the app never holds.
 */
export const incidentsQuery = (daemon: Reader) =>
  infiniteQueryOptions({
    queryKey: daemonKey(daemon.id, 'security', 'incidents'),
    initialPageParam: null as number | null,
    queryFn: async ({ pageParam }): Promise<SecurityIncidents> =>
      unwrap(
        await createDaemonClient(daemon).GET('/v1/security/incidents', {
          params: { query: pageParam === null ? {} : { before: pageParam } },
        }),
      ),
    getNextPageParam: (last) => last.next_before,
    refetchInterval: (query) => (query.state.data?.pages[0]?.incidents.some((i) => i.state === 'open') ? REFRESH_MS : IDLE_REFRESH_MS),
    retry: false,
  })

/** One incident in full (`/v1/security/incidents/{id}`): the one a Todo row's History names when it is not on a
 *  page loaded yet (an older, ended one). Its own resource: read again only while it is open (an ended one does
 *  not change); read at all only while `enabled`. */
export const incidentQuery = (daemon: Reader, id: number, enabled = true) =>
  queryOptions({
    queryKey: daemonKey(daemon.id, 'security', 'incident', id),
    enabled,
    queryFn: async (): Promise<SecurityIncident> =>
      unwrap(await createDaemonClient(daemon).GET('/v1/security/incidents/{incident_id}', { params: { path: { incident_id: id } } })),
    refetchInterval: (query) => (query.state.data?.state === 'open' ? REFRESH_MS : false),
    retry: false,
  })

/** One daemon's security events (the audit log's security slice), newest first, a page at a time. Read once
 *  per visit: events only come, and "Show older" pages back. */
export const securityEventsQuery = (daemon: Reader) =>
  infiniteQueryOptions({
    queryKey: daemonKey(daemon.id, 'security', 'events'),
    initialPageParam: null as number | null,
    queryFn: async ({ pageParam }): Promise<SecurityEvents> =>
      unwrap(
        await createDaemonClient(daemon).GET('/v1/security/events', {
          params: { query: pageParam === null ? {} : { before: pageParam } },
        }),
      ),
    getNextPageParam: (last) => last.next_before,
    retry: false,
  })

export function useIncidents(daemon: Reader) {
  return useInfiniteQuery(incidentsQuery(daemon))
}

/** The incident `id` names, read on its own only while `enabled` (not on a loaded page). */
export function useIncident(daemon: Reader, id: number | undefined, enabled: boolean) {
  return useQuery(incidentQuery(daemon, id ?? 0, enabled && id !== undefined))
}

export function useSecurityEvents(daemon: Reader) {
  return useInfiniteQuery(securityEventsQuery(daemon))
}
