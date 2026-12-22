import { useEffect } from 'react'
import { markRejected, useDaemonsStore, usePairedDaemons } from '@/lib/daemons/store'
import { daemonKey, queryClient } from '@/lib/query'
import { countResync } from '@/lib/diagnostics'
import { ScreenBases } from './screen-patch'
import { SessionsBase } from './sessions-base'
import { DaemonStream } from './stream'
import { setStreamStatus } from './stream-status'
import { ranCommands } from '../outbox'
import { mergeItems, otherThread, startedOver, threads } from './conversation'
import type { ServerFrame, ConversationItem, Session, StreamSubscribe } from './types'
import { onResume } from '../resume'

const streams = new Map<string, { stream: DaemonStream; signature: string; stop: () => void }>()
const opened = new Set<string>() // daemons whose stream was open before

/** A conversation subscription the daemon refused (an error frame naming it: it could not read it yet) is
 *  sent again after these waits, the last repeating, until its items come. The daemon keeps trying too;
 *  this also covers one that stopped. */
export const RESUBSCRIBE_MS = [2_000, 5_000, 15_000, 60_000]
/** A whole list asked for, as changes did not fit, is asked for again when it has not come after these waits: it may have
 *  come unreadable, and no changes are taken until one is read. After the last, whole lists are asked for, once: the next
 *  one then makes up for it. A slow connection brings it late, which is no fault of the changes and not counted as one. */
export const WHOLE_LATE_MS = [15_000, 30_000, 60_000]
/** The session list: whole once, then what changed (a daemon older than that sends whole lists). */
const SESSIONS = { type: 'subscribe', topic: 'sessions', history: 0, changes: true } as const
const refused = new Map<string, { tries: number; timer: ReturnType<typeof setTimeout> }>() // daemon/session

export { useStreamStatus } from './stream-status'

/** Keeps one stream per paired daemon (mounted once, in the root layout). */
export function useDaemonStreams() {
  const daemons = usePairedDaemons() // a hub's node only while the hub is down
  useEffect(() => {
    const wanted = new Map(daemons.map((d) => [d.id, d]))
    for (const [id, entry] of streams) {
      const daemon = wanted.get(id)
      if (!daemon || entry.signature !== `${daemon.url} ${daemon.token}`) {
        entry.stop()
        streams.delete(id)
      }
    }
    for (const daemon of wanted.values()) {
      if (streams.has(daemon.id)) continue
      const bases = new ScreenBases() // what screen patches build on (`screen-patch.ts`)
      const listed = new SessionsBase() // what session changes build on
      let late: ReturnType<typeof setTimeout> | undefined // the one wait for a whole list
      const awaitWhole = (tries = 0) => {
        clearTimeout(late)
        if (tries === WHOLE_LATE_MS.length) return
        late = setTimeout(() => {
          if (tries < WHOLE_LATE_MS.length - 1)
            stream.resubscribe(SESSIONS) // as it is asked for now
          else stream.insteadForNow({ ...SESSIONS, changes: false })
          awaitWhole(tries + 1)
        }, WHOLE_LATE_MS[tries])
      }
      const show = (sessions: Session[]) => void queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), sessions)
      const stream = new DaemonStream(daemon, {
        onStatus: (status) => {
          clearTimeout(late) // another connection starts with a whole list
          // Open again: every conversation shown is read again, as what came meanwhile was never sent.
          if (status === 'open' && opened.has(daemon.id))
            void queryClient.refetchQueries({ queryKey: daemonKey(daemon.id, 'conversation'), type: 'active' })
          if (status === 'open') {
            opened.add(daemon.id)
            listed.clear()
          }
          setStreamStatus(daemon.id, status)
        },
        onRejected: () => markRejected(daemon.id),
        onAuth: (method) => {
          if (daemon.streamAuth !== method) useDaemonsStore.getState().update(daemon.id, { streamAuth: method })
        },
        // No longer subscribed: a conversation refused is not sent again.
        onUnsubscribe: (message) => {
          if (message.topic === 'conversation' && message.session_id) settled(`${daemon.id}/${message.session_id}`)
        },
        onFrame: (frame) => {
          if (frame.type === 'sessions') {
            clearTimeout(late)
            listed.whole(frame)
            show(frame.sessions)
          } else if (frame.type === 'sessions_changes') {
            // Shown also when nothing changed: the page may hold a list it read itself, older than this one.
            if (listed.take(frame, show) !== 'resync') return
            countResync()
            if (listed.again()) stream.resubscribe(SESSIONS)
            else stream.insteadForNow({ ...SESSIONS, changes: false })
            awaitWhole()
          } else if (frame.type === 'screen') {
            bases.whole(frame.session_id, frame.ansi, frame.seq)
            queryClient.setQueryData(daemonKey(daemon.id, 'screen', frame.session_id), frame.ansi)
          } else if (frame.type === 'screen_patch') {
            const ansi = bases.patch(frame.session_id, frame.base, frame.seq, frame.ops)
            if (ansi === null) stream.resubscribe({ type: 'subscribe', topic: 'screen', session_id: frame.session_id, history: 0 })
            else queryClient.setQueryData(daemonKey(daemon.id, 'screen', frame.session_id), ansi)
          } else if (frame.type === 'conversation') {
            settled(`${daemon.id}/${frame.session_id}`)
            const key = daemonKey(daemon.id, 'conversation', frame.session_id)
            const shown = queryClient.getQueryData<ConversationItem[]>(key)
            const shownThread = threads.get(`${daemon.id}/${frame.session_id}`)
            if (startedOver(shown, frame.items, frame.thread, shownThread)) {
              if (otherThread(shownThread, frame.thread)) ranCommands(`${daemon.id}/${frame.session_id}`, frame.thread!, Date.now())
              void queryClient.refetchQueries({ queryKey: key, exact: true })
            } else queryClient.setQueryData<ConversationItem[]>(key, (shown) => mergeItems(shown, frame.items))
          } else if (frame.type === 'error' && frame.topic === 'conversation' && frame.session_id) {
            const sessionId = frame.session_id
            const key = `${daemon.id}/${sessionId}`
            const tries = refused.get(key)?.tries ?? 0
            settled(key)
            const timer = setTimeout(
              () => stream.resubscribe({ type: 'subscribe', topic: 'conversation', session_id: sessionId, history: 0 }),
              RESUBSCRIBE_MS[Math.min(tries, RESUBSCRIBE_MS.length - 1)],
            )
            refused.set(key, { tries: tries + 1, timer })
          } else if (frame.type === 'spoken') for (const heard of spokenListeners) heard(daemon.id, frame)
        },
      })
      stream.subscribe(SESSIONS)
      stream.start()
      const stop = () => {
        clearTimeout(late)
        stream.stop()
      }
      streams.set(daemon.id, { stream, signature: `${daemon.url} ${daemon.token}`, stop })
    }
  }, [daemons])
}

/** Its items came: no longer sent again. */
function settled(key: string) {
  const entry = refused.get(key)
  if (!entry) return
  clearTimeout(entry.timer)
  refused.delete(key)
}

/** Back (`onResume`): what the page shows is asked for again at once, not only when it next would be. */
onResume(() => void queryClient.refetchQueries({ type: 'active' }))

/** Subscribes to a topic on a daemon's stream for as long as the calling component is mounted. */
/** Who takes the daemons' spoken summaries (`spoken` frames: Live's Read aloud). */
export const spokenListeners = new Set<(daemonId: string, frame: Extract<ServerFrame, { type: 'spoken' }>) => void>()

/** Sends a subscription the page holds again, as opening its view again would: the daemon could not take
 *  it when it was sent (just after it restarted, it did not know the session yet). */
export function resubscribe(daemonId: string, message: StreamSubscribe) {
  streams.get(daemonId)?.stream.resubscribe(message)
}

export function useStreamSubscription(daemonId: string, message: StreamSubscribe | null) {
  const key = message ? JSON.stringify(message) : null
  useEffect(() => {
    if (!key) return
    return streams.get(daemonId)?.stream.subscribe(JSON.parse(key) as StreamSubscribe)
  }, [daemonId, key])
}

/** A daemon marked rejected gets one check per app start: if its token works after all (the 401 came
 *  from something in front of it, or the device was paired again elsewhere), it is used again. */
export function useRecheckRejected() {
  const rejected = useDaemonsStore((s) =>
    s.daemons
      .filter((d) => d.rejected && d.token)
      .map((d) => d.id)
      .join(','),
  )
  useEffect(() => {
    for (const id of rejected.split(',').filter(Boolean)) {
      const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === id)
      if (!daemon?.token) continue
      void fetch(`${daemon.url}/v1/me`, { headers: { Authorization: `Bearer ${daemon.token}` } })
        .then((res) => {
          if (res.ok) useDaemonsStore.getState().update(id, { rejected: false })
        })
        .catch(() => undefined)
    }
    // Once per app start (and when the set of rejected daemons changes).
  }, [rejected])
}
