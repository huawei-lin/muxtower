import { useEffect, useRef } from 'react'
import { ApiError, createDaemonClient, unwrap } from '@/lib/api/client'
import { useStreamStatus } from '@/lib/api/stream-status'
import { DOWN_AFTER_MS, PROBE_EVERY_MS, REFRESH_EVERY_MS, nodesBack, probeOf, useFallback, type Probe } from './fallback'
import { SETTLE_MS, onResume, settling } from '../resume'
import { markRejected, useDaemonsStore } from './store'
import type { Daemon } from './types'

const TICK_MS = 3_000
const RESUME_PROBE_MS = 2_000 // after coming back: the hub is asked with a short wait, twice
const RESUME_RETRY_MS = 1_000

/** 'rejected': the hub itself refused this device's token (revoked): it is marked so and asked no more, as
 *  every other call to it is (asking on a timer would count as guessing there, and at fail2ban). */
async function probe(hub: Daemon, timeoutMs = 5_000): Promise<Probe | 'rejected'> {
  const client = createDaemonClient(hub)
  try {
    const res = await client.GET('/v1/me', { signal: AbortSignal.timeout(timeoutMs) })
    unwrap(res)
    return 'up'
  } catch (error) {
    if (error instanceof ApiError && error.tokenRejected) {
      markRejected(hub.id)
      return 'rejected'
    }
    if (error instanceof ApiError) return probeOf({ status: error.status, gate: error.blockedByGate })
    return probeOf({ error })
  }
}

/** Mounted once (root layout): finds hubs that stop answering and lets the app reach their nodes directly,
 *  goes back to a hub once it answers with its nodes linked again, and while a hub answers, keeps the
 *  addresses and tokens it hands over fresh (`fallback.ts`). */
export function useHubFallback() {
  const status = useStreamStatus((s) => s.status)
  const statusRef = useRef(status)
  statusRef.current = status
  const memory = useRef(new Map<string, { closedSince?: number; probed?: number; refreshed?: number }>())

  useEffect(() => {
    let busy = false
    const tick = async () => {
      if (busy) return
      busy = true
      try {
        const { daemons, setDirect } = useDaemonsStore.getState()
        const { down, setDown } = useFallback.getState()
        const now = Date.now()
        const away = settling(now) // hidden, or just back: what failed says nothing yet
        for (const hub of daemons.filter((d) => !d.via && d.token && !d.rejected)) {
          const seen = memory.current.get(hub.id) ?? {}
          memory.current.set(hub.id, seen)
          if (away && !(hub.id in down)) {
            seen.closedSince = undefined // a socket closed in the background is no outage: count from now
            continue
          }
          const nodes = daemons.filter((d) => d.via === hub.id).map((d) => d.node ?? d.name)
          const open = statusRef.current[hub.id] === 'open'
          if (hub.id in down) {
            if (now - (seen.probed ?? 0) < PROBE_EVERY_MS) continue
            seen.probed = now
            const probed = await probe(hub)
            if (probed === 'rejected') setDown(hub.id, false) // up, and no longer this device's: nothing to go around
            if (probed === 'down' || probed === 'rejected') continue
            const linked = await createDaemonClient(hub)
              .GET('/v1/nodes')
              .then(unwrap)
              .catch(() => null)
            if (linked && nodesBack(linked, nodes)) setDown(hub.id, false)
            continue
          }
          if (open) {
            seen.closedSince = undefined
            if (now - (seen.refreshed ?? 0) >= REFRESH_EVERY_MS) {
              seen.refreshed = now
              const found = await createDaemonClient(hub)
                .POST('/v1/nodes/direct')
                .then(unwrap)
                .catch(() => null)
              if (found) setDirect(hub.id, found) // an older hub has none to hand over: nothing changes
            }
            continue
          }
          seen.closedSince ??= now
          if (nodes.length && now - seen.closedSince >= DOWN_AFTER_MS && now - (seen.probed ?? 0) >= PROBE_EVERY_MS) {
            seen.probed = now
            if ((await probe(hub)) === 'down') setDown(hub.id, true)
          }
        }
      } finally {
        busy = false
      }
    }
    const timer = setInterval(() => void tick(), TICK_MS)
    void tick()
    // Back: a hub taken for down is asked again at once (it may well answer now), not at its next probe;
    // once settled, one whose stream is still not back is asked too, twice, and taken for down only if
    // neither answers: a real outage shows about 8 s after coming back, never one from the time away.
    let confirm: ReturnType<typeof setTimeout> | undefined
    const stop = onResume(() => {
      for (const seen of memory.current.values()) seen.probed = undefined
      void tick()
      clearTimeout(confirm)
      confirm = setTimeout(() => void confirmDown(), SETTLE_MS + 50)
    })
    const confirmDown = async () => {
      const { daemons } = useDaemonsStore.getState()
      const { down, setDown } = useFallback.getState()
      for (const hub of daemons.filter((d) => !d.via && d.token && !d.rejected && !(d.id in down))) {
        if (statusRef.current[hub.id] === 'open' || !daemons.some((d) => d.via === hub.id)) continue
        if ((await probe(hub, RESUME_PROBE_MS)) !== 'down') continue
        await new Promise((r) => setTimeout(r, RESUME_RETRY_MS))
        if (statusRef.current[hub.id] === 'open') continue
        if ((await probe(hub, RESUME_PROBE_MS)) === 'down') setDown(hub.id, true)
      }
    }
    return () => {
      clearInterval(timer)
      clearTimeout(confirm)
      stop()
    }
  }, [])
}
