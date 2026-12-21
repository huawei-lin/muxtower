import { infiniteQueryOptions, useInfiniteQuery } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { SecurityEvents, SecurityIncidents } from '@/lib/api/types'
import type { DaemonConnection } from '@/lib/api/client'
import { daemonKey } from '@/lib/query'

/** A daemon to read from: its id (the query's key) and how to reach it. */
type Reader = DaemonConnection & { id: string }

/** How often an open history is read again: an open incident's counts move every minute. */
const REFRESH_MS = 60_000

/**
 * One daemon's security incidents, newest first, a page at a time (`before`: the `next_before` of the last page).
 * The one factory for this resource: every hook and prefetch of it uses this. A device's token only: the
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
    refetchInterval: REFRESH_MS,
    retry: false,
  })

/** One daemon's security events (the audit log's security slice), newest first, a page at a time. */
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
    refetchInterval: REFRESH_MS,
    retry: false,
  })

export function useIncidents(daemon: Reader) {
  return useInfiniteQuery(incidentsQuery(daemon))
}

export function useSecurityEvents(daemon: Reader) {
  return useInfiniteQuery(securityEventsQuery(daemon))
}
