import { hashKey, queryOptions, useMutation, useQueries, type QueryClient } from '@tanstack/react-query'
import { ApiError, createDaemonClient, unwrap } from '@/lib/api/client'
import { codesLimited, issuedCode } from '@/lib/api/pair-code'
import type { PairRequestTarget, PairRequestView } from '@/lib/api/types'
import { usePairedDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { daemonKey } from '@/lib/query'
import { shortCodeChars, type RequestLookup } from '../model/request-link'

/** The daemons this device paired with itself (a hub's nodes are reached through it): where a request is looked
 *  up, and what Allow pairs the new device with. */
export function useOwnPairedDaemons(): Daemon[] {
  return usePairedDaemons().filter((d) => !d.via)
}

/** The one key of a find: what `findRequestOptions` asks under and `forgetFind` drops. */
const findKey = (daemonId: string, lookup: RequestLookup) =>
  daemonKey(daemonId, 'pair-request-find', ...('ticket' in lookup ? ['r', lookup.ticket.id] : ['c', shortCodeChars(lookup.shortCode)]))

/** One daemon's answer to "do you hold this request?" (`POST /v1/pair/requests/find`, this device's token, at the
 *  address this device knows it by: never the one in a QR). None (404) when it holds none so. Asked once: finds
 *  are limited per device, so never again on focus or remount. */
export const findRequestOptions = (daemon: Daemon, lookup: RequestLookup) =>
  queryOptions({
    queryKey: findKey(daemon.id, lookup),
    queryFn: async (): Promise<PairRequestView | null> => {
      const body =
        'ticket' in lookup
          ? { id: lookup.ticket.id, approve_secret: lookup.ticket.secret }
          : { short_code: shortCodeChars(lookup.shortCode) }
      try {
        return unwrap(await createDaemonClient(daemon).POST('/v1/pair/requests/find', { body }))
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      }
    },
    staleTime: Infinity,
    gcTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

/** Drops what every daemon answered for `lookup` (once it is decided): a later look-up asks again, never shows the
 *  request as it was. */
export function forgetFind(client: QueryClient, lookup: RequestLookup) {
  // Whichever daemon a query is of (the key's second part), it is this find when the whole key is the find's.
  client.removeQueries({ predicate: (q) => hashKey(q.queryKey) === hashKey(findKey(String(q.queryKey[1]), lookup)) })
}

export interface FoundRequest {
  host: Daemon
  view: PairRequestView
}

export interface FindResult {
  /** The daemon holding it, and what it says of it. */
  found: FoundRequest | null
  /** Still asking some daemon, and none has it yet. */
  pending: boolean
  /** Daemons that could not answer (unreachable, limited, refused), when none has it. */
  failed: Array<{ daemon: Daemon; error: Error }>
}

/** Asks each own daemon for the request at once; the first that holds it is its host. */
export function useFindRequest(lookup: RequestLookup | null): FindResult {
  const daemons = useOwnPairedDaemons()
  return useQueries({
    queries: lookup ? daemons.map((d) => findRequestOptions(d, lookup)) : [],
    combine: (results) => {
      const at = results.findIndex((r) => r.data)
      if (at >= 0) return { found: { host: daemons[at]!, view: results[at]!.data! }, pending: false, failed: [] }
      return {
        found: null,
        pending: results.some((r) => r.isPending),
        failed: results.flatMap((r, i) => (r.error ? [{ daemon: daemons[i]!, error: r.error }] : [])),
      }
    },
  })
}

export interface Allowed {
  view: PairRequestView
  /** Every daemon the new device was given a code for (the host first). */
  paired: string[]
  /** Own daemons that gave no code (unreachable, refused; with the wait where too many were asked for): the new
   *  device is not paired with them. */
  missed: string[]
}

/** Allow: a fresh one-time code from each other own daemon (`POST /v1/pair/codes`, as "Add another device"),
 *  then the host's allow with them (it adds its own). A daemon that gives none is left out and said so. */
export function useAllowRequest() {
  const daemons = useOwnPairedDaemons()
  return useMutation({
    mutationFn: async ({ host, id }: { host: Daemon; id: string }): Promise<Allowed> => {
      const others = daemons.filter((d) => d.id !== host.id)
      const codes = await Promise.allSettled(
        others.map(async (d): Promise<PairRequestTarget> => {
          const code = issuedCode(unwrap(await createDaemonClient(d).POST('/v1/pair/codes')))
          return { url: d.url, name: d.name, code: code.code }
        }),
      )
      const targets = codes.flatMap((c) => (c.status === 'fulfilled' ? [c.value] : []))
      const missed = others.flatMap((d, i) => {
        const code = codes[i]!
        if (code.status === 'fulfilled') return []
        const why = codesLimited(code.reason)
        return [why ? `${d.name} (${why})` : d.name]
      })
      const view = unwrap(await createDaemonClient(host).POST('/v1/pair/requests/allow', { body: { id, targets } }))
      return { view, paired: [host.name, ...targets.map((t) => t.name ?? t.url ?? '')], missed }
    },
  })
}

export function useDenyRequest() {
  return useMutation({
    mutationFn: async ({ host, id }: { host: Daemon; id: string }) =>
      unwrap(await createDaemonClient(host).POST('/v1/pair/requests/deny', { body: { id } })),
  })
}
