import { useEffect } from 'react'
import { markRejected, useDaemonsStore, usePairedDaemons } from '@/lib/daemons/store'
import { daemonKey, queryClient } from '@/lib/query'
import { ScreenBases } from './screen-patch'
import { DaemonStream } from './stream'
import { setStreamStatus } from './stream-status'
import { mergeItems } from './conversation'
import type { ServerFrame, ConversationItem, StreamSubscribe } from './types'
import { onResume } from '../resume'

const streams = new Map<string, { stream: DaemonStream; signature: string }>()
const opened = new Set<string>() // daemons whose stream was open before

export { useStreamStatus } from './stream-status'

/** Keeps one stream per paired daemon (mounted once, in the root layout). */
export function useDaemonStreams() {
  const daemons = usePairedDaemons() // a hub's node only while the hub is down
  useEffect(() => {
    const wanted = new Map(daemons.map((d) => [d.id, d]))
    for (const [id, entry] of streams) {
      const daemon = wanted.get(id)
      if (!daemon || entry.signature !== `${daemon.url} ${daemon.token}`) {
        entry.stream.stop()
        streams.delete(id)
      }
    }
    for (const daemon of wanted.values()) {
      if (streams.has(daemon.id)) continue
      const bases = new ScreenBases() // what screen patches build on (`screen-patch.ts`)
      const stream = new DaemonStream(daemon, {
        onStatus: (status) => {
          // Open again: every conversation shown is read again, as what came meanwhile was never sent.
          if (status === 'open' && opened.has(daemon.id))
            void queryClient.refetchQueries({ queryKey: daemonKey(daemon.id, 'conversation'), type: 'active' })
          if (status === 'open') opened.add(daemon.id)
          setStreamStatus(daemon.id, status)
        },
        onRejected: () => markRejected(daemon.id),
        onAuth: (method) => {
          if (daemon.streamAuth !== method) useDaemonsStore.getState().update(daemon.id, { streamAuth: method })
        },
        onFrame: (frame) => {
          if (frame.type === 'sessions') queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), frame.sessions)
          else if (frame.type === 'screen') {
            bases.whole(frame.session_id, frame.ansi, frame.seq)
            queryClient.setQueryData(daemonKey(daemon.id, 'screen', frame.session_id), frame.ansi)
          } else if (frame.type === 'screen_patch') {
            const ansi = bases.patch(frame.session_id, frame.base, frame.seq, frame.ops)
            if (ansi === null) stream.resubscribe({ type: 'subscribe', topic: 'screen', session_id: frame.session_id, history: 0 })
            else queryClient.setQueryData(daemonKey(daemon.id, 'screen', frame.session_id), ansi)
          } else if (frame.type === 'conversation')
            queryClient.setQueryData<ConversationItem[]>(daemonKey(daemon.id, 'conversation', frame.session_id), (shown) =>
              mergeItems(shown, frame.items),
            )
          else if (frame.type === 'spoken') for (const heard of spokenListeners) heard(daemon.id, frame)
        },
      })
      stream.subscribe({ type: 'subscribe', topic: 'sessions', history: 0 })
      stream.start()
      streams.set(daemon.id, { stream, signature: `${daemon.url} ${daemon.token}` })
    }
  }, [daemons])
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
