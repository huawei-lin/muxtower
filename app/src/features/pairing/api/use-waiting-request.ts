import { queryOptions, useQuery } from '@tanstack/react-query'
import { ApiError, createDaemonClient, unwrap } from '@/lib/api/client'
import type { PairRequestStatus } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import type { Daemon } from '@/lib/daemons/types'
import { dropRequest, heldRequest, holdRequest, type HeldRequest } from '../model/held-request'
import type { PairTarget } from '../pair-link'
import { claimTargets, type ClaimOutcome } from './use-pairing'

/** How often the waiting device asks for its answer (`docs/design.md`: every 2 s). */
export const POLL_MS = 2_000
/** A 429 without a Retry-After the browser can read waits this long. */
export const DEFAULT_RETRY_AFTER_S = 60
const MAX_LIMITED_RETRIES = 20

export const isLimited = (error: unknown): error is ApiError => error instanceof ApiError && error.status === 429
const retryLimited = (count: number, error: unknown) => isLimited(error) && count < MAX_LIMITED_RETRIES
/** How long a 429 asks to wait, in seconds (at least one). */
export const retryAfterOf = (error: unknown) => Math.max(1, (isLimited(error) ? error.retryAfter : undefined) ?? DEFAULT_RETRY_AFTER_S)
const limitedDelay = (_: number, error: unknown) => retryAfterOf(error) * 1000

/** The request this browser shows, at the daemon it opened: the one held for that address (a reload), else a
 *  new one (`POST /v1/pair/requests`, public). `round` makes a new one (a fresh code after one expired or was
 *  denied). A 429 is tried again after its Retry-After (`failureReason` says so meanwhile); a 409 (nothing here
 *  could allow it) is final. */
export const waitingRequestOptions = (daemon: Daemon, round: number, deviceName: string) =>
  queryOptions({
    queryKey: daemonKey(daemon.id, 'pair-request', round),
    queryFn: async (): Promise<HeldRequest> => {
      const held = heldRequest(daemon.url)
      if (held) return held
      const client = createDaemonClient({ url: daemon.url, token: null })
      const made = unwrap(await client.POST('/v1/pair/requests', { body: { device_name: deviceName } }))
      const request = { ...made, deviceName }
      holdRequest(daemon.url, request)
      return request
    },
    staleTime: Infinity,
    gcTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: retryLimited,
    retryDelay: limitedDelay,
  })

export function useWaitingRequest(daemon: Daemon, round: number, deviceName: string) {
  return useQuery(waitingRequestOptions(daemon, round, deviceName))
}

export type WaitOutcome =
  { state: 'pending' } | { state: 'denied' } | { state: 'allowed'; outcomes: Array<ClaimOutcome & { target: PairTarget }> }

/** The answer's codes as targets to claim: the request's own (`url: null`) at the address this browser opened. */
export function targetsOf(status: PairRequestStatus, ownUrl: string): PairTarget[] {
  return (status.targets ?? []).map((t) => ({ url: t.url ?? ownUrl, code: t.code, name: t.name ?? undefined }))
}

/** The waiting device's poll (`…/status` with its `waiter_key`, every `POLL_MS` while pending). Allowed: each
 *  code is claimed at its daemon at once (each mints this device its own token), then the held request is
 *  dropped. Denied: dropped too (the daemon says so once). A 404 (gone, expired) or 401 (not ours) ends it. */
export const requestAnswerOptions = (daemon: Daemon, request: HeldRequest | undefined) =>
  queryOptions({
    queryKey: daemonKey(daemon.id, 'pair-request-status', request?.id ?? null),
    queryFn: async (): Promise<WaitOutcome> => {
      if (!request) throw new Error('no pairing request to wait on')
      const client = createDaemonClient({ url: daemon.url, token: null })
      let status: PairRequestStatus
      try {
        status = unwrap(await client.POST('/v1/pair/requests/status', { body: { id: request.id, waiter_key: request.waiter_key } }))
      } catch (error) {
        if (error instanceof ApiError && (error.status === 404 || error.status === 401)) dropRequest(daemon.url)
        throw error
      }
      if (status.state === 'pending') return { state: 'pending' }
      dropRequest(daemon.url)
      if (status.state === 'denied') return { state: 'denied' }
      const targets = targetsOf(status, daemon.url)
      const outcomes = await claimTargets(targets, status.device_name)
      return { state: 'allowed', outcomes: outcomes.map((o, i) => ({ ...o, target: targets[i]! })) }
    },
    refetchInterval: (query) => (query.state.data && query.state.data.state !== 'pending' ? false : query.state.error ? false : POLL_MS),
    enabled: !!request,
    refetchIntervalInBackground: true,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    staleTime: 0,
    gcTime: 0,
    retry: retryLimited,
    retryDelay: limitedDelay,
  })

export function useRequestAnswer(daemon: Daemon, request: HeldRequest | undefined) {
  return useQuery(requestAnswerOptions(daemon, request))
}
