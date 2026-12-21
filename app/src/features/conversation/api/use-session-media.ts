import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useSyncExternalStore } from 'react'
import { unwrap } from '@/lib/api/client'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { mediaKind } from '@/lib/media'
import { daemonKey } from '@/lib/query'
import { isGone } from './use-shared-file'

/** A picture or video an item shows (`ConversationItem.media`): a file it names, by its path as written, or
 *  an image inside a tool's result, by its item and place. */
export type MediaTarget = { from: 'file'; path: string } | { from: 'inline'; seq: number; index: number; inlineId?: string }

export const mediaKey = (daemonId: string, sessionId: string, t: MediaTarget) =>
  t.from === 'file'
    ? daemonKey(daemonId, 'media', sessionId, 'file', t.path)
    : daemonKey(daemonId, 'media', sessionId, 'inline', t.seq, t.index, ...(t.inlineId === undefined ? [] : [t.inlineId]))

/**
 * Its bytes, fetched with the daemon's token as a blob (an <img> or <video> could not send it), for an object
 * URL: whole, at most 25 MB (the daemon refuses more, 413), so a video seeks within it with no Range of its
 * own and no token in a URL. A thumbnail and its large view share it. Kept for the page's life; asked again
 * only by `refetch` (its machine was away). Nothing is asked for without a `target`, nor while not `enabled`
 * (a video's tile: what an earlier open found is read all the same).
 */
export function useSessionMedia(daemonId: string, sessionId: string, target: MediaTarget | undefined, enabled = true) {
  const client = useDaemonClient(daemonId)
  return useQuery<Blob>({
    queryKey: target ? mediaKey(daemonId, sessionId, target) : daemonKey(daemonId, 'media', sessionId, '-'),
    enabled: enabled && client !== null && target !== undefined,
    staleTime: Infinity,
    retry: false,
    queryFn: async () =>
      unwrap(
        target!.from === 'file'
          ? await client!.GET('/v1/sessions/{session_id}/media', {
              params: { path: { session_id: sessionId }, query: { path: target!.path } },
              parseAs: 'blob',
              cache: 'no-store',
            })
          : target!.inlineId !== undefined
            ? await client!.GET('/v1/sessions/{session_id}/items/{seq}/media/{index}/identified/{inline_id}', {
                params: { path: { session_id: sessionId, seq: target!.seq, index: target!.index, inline_id: target!.inlineId } },
                parseAs: 'blob',
              })
            : await client!.GET('/v1/sessions/{session_id}/items/{seq}/media/{index}', {
                params: { path: { session_id: sessionId, seq: target!.seq, index: target!.index } },
                parseAs: 'blob',
              }),
      ),
  })
}

const NONE: ReadonlySet<string> = new Set()

/** The gallery keys (`GalleryMedia.key`) of a session's pictures and videos that cannot show, as the query
 *  cache knows them once a thumbnail asked: any failed file or inline image, an old daemon's image by path,
 *  a shared file answered 404. The gallery leaves them out. Read from the cache; nothing is fetched here. */
export function useUnshownMedia(daemonId: string, sessionId: string): ReadonlySet<string> {
  const cache = useQueryClient().getQueryCache()
  const snapshot = useCallback(() => {
    const keys: string[] = []
    for (const q of cache.findAll({ queryKey: daemonKey(daemonId) })) {
      const [, , what, session, ...rest] = q.queryKey as unknown[]
      if (session !== sessionId || !q.state.error) continue
      if (what === 'media' && rest[0] === 'file') keys.push(`file:${String(rest[1])}`)
      else if (what === 'media' && rest[0] === 'inline')
        keys.push(`inline:${String(rest[1])}:${String(rest[2])}${rest[3] === undefined ? '' : ':' + String(rest[3])}`)
      else if (what === 'image') keys.push(String(rest[0]))
      else if (what === 'shared' && isGone(q.state.error)) keys.push(`shared:${String(rest[0])}`)
    }
    return keys.sort().join('\n')
  }, [cache, daemonId, sessionId])
  const subscribe = useCallback((changed: () => void) => cache.subscribe(changed), [cache])
  const keys = useSyncExternalStore(subscribe, snapshot, snapshot)
  return useMemo(() => (keys ? new Set(keys.split('\n')) : NONE), [keys])
}

const seenByClient = new WeakMap<QueryClient, Map<string, { seq: number; fileRefs: number }>>()

function seenMapOf(client: QueryClient) {
  let map = seenByClient.get(client)
  if (!map) seenByClient.set(client, (map = new Map()))
  return map
}

/**
 * Invalidates cached file-backed images for a session when newer conversation turns arrive (an agent often
 * overwrites an image file in place across turns). Videos and immutable inline snapshots are left alone.
 */
export function useRefreshFileMedia(daemonId: string | undefined, sessionId: string | undefined, items: ConversationItem[] | undefined) {
  const client = useQueryClient()
  useEffect(() => {
    if (!daemonId || !sessionId || !items?.length) return
    let latestSeq = -1
    let fileRefs = 0
    for (const item of items) {
      if (item.seq > latestSeq) latestSeq = item.seq
      if (item.media?.length) {
        for (const m of item.media) if (m.source === 'file') fileRefs += 1
      } else if (item.images?.length) {
        fileRefs += item.images.length
      }
    }
    if (latestSeq < 0) return
    const key = `${daemonId}\0${sessionId}`
    const seen = seenMapOf(client)
    const prev = seen.get(key)
    if (!prev) {
      seen.set(key, { seq: latestSeq, fileRefs })
      return
    }
    const reset = latestSeq < prev.seq
    const grewRefs = fileRefs > prev.fileRefs
    const hasNewReplyOrFile =
      reset ||
      grewRefs ||
      items.some(
        (item) =>
          item.seq > prev.seq &&
          (item.kind === 'reply' || Boolean(item.media?.some((m) => m.source === 'file')) || Boolean(item.images?.length)),
      )
    if (latestSeq === prev.seq && !grewRefs) return
    seen.set(key, { seq: latestSeq, fileRefs })
    if (!hasNewReplyOrFile) return
    void client.invalidateQueries({
      predicate: (q) => {
        const [scope, id, what, session, kindOrPath, maybePath] = q.queryKey as unknown[]
        if (scope !== 'daemon' || id !== daemonId || session !== sessionId) return false
        if (what === 'media' && kindOrPath === 'file' && typeof maybePath === 'string') return mediaKind(maybePath) !== 'video'
        if (what === 'image' && typeof kindOrPath === 'string') return mediaKind(kindOrPath) !== 'video'
        return false
      },
    })
  }, [client, daemonId, sessionId, items])
}
