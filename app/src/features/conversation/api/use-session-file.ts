import { useMutation, useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { saveBlob } from '@/lib/save-blob'

export type SessionFileResult = { kind: 'blob'; blob: Blob } | { kind: 'too-large'; size: number | null; maxBytes: number | null }

export interface DownloadProgress {
  loaded: number
  total: number | null
}

function readSize(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null
}

/** A local file linked in a session's conversation (`GET /v1/sessions/{session_id}/file?path=...`), fetched
 *  with the daemon's token from the machine the session runs on (proxied over the node link when remote).
 *  Keyed by `openId` so explicitly closing and reopening fetches fresh disk content, while staying open across
 *  session/tab switches reuses the cached blob with no reload flash or focus-triggered refetch.
 *  When the file exceeds the inline preview cap (413), returns `{ kind: 'too-large', size, maxBytes }` so the
 *  viewer can render a download page instead of an error. */
export function useSessionFile(daemonId: string, sessionId: string, path: string | null, openId = 0) {
  const client = useDaemonClient(daemonId)
  return useQuery<SessionFileResult>({
    queryKey: daemonKey(daemonId, 'session-file', sessionId, path, openId),
    enabled: client !== null && path !== null,
    staleTime: Infinity,
    gcTime: 10 * 60_000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
    queryFn: async () => {
      const result = await client!.GET('/v1/sessions/{session_id}/file', {
        params: { path: { session_id: sessionId }, query: { path: path! } },
        parseAs: 'blob',
      })
      if (result.response.status === 413) {
        const body = result.error as { size?: unknown; max_bytes?: unknown } | undefined
        return {
          kind: 'too-large',
          size: readSize(body?.size),
          maxBytes: readSize(body?.max_bytes),
        }
      }
      return { kind: 'blob', blob: unwrap(result) }
    },
  })
}

/** Downloads a linked session file of any size (`download=true`), reporting streamed progress when available
 *  and saving it via `saveBlob` under `name`. */
export function useDownloadSessionFile(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  return useMutation({
    mutationFn: async ({ path, name, onProgress }: { path: string; name: string; onProgress?: (progress: DownloadProgress) => void }) => {
      if (!client) throw new Error('This daemon is not paired here')
      const result = await client.GET('/v1/sessions/{session_id}/file', {
        params: { path: { session_id: sessionId }, query: { path, download: true } },
        parseAs: 'stream',
      })
      const stream = unwrap(result) as ReadableStream<Uint8Array<ArrayBuffer>> | null
      const totalHeader = Number(result.response.headers.get('content-length'))
      const total = Number.isFinite(totalHeader) && totalHeader > 0 ? totalHeader : null
      if (!stream) {
        saveBlob(new Blob([], { type: 'application/octet-stream' }), name)
        return
      }
      const reader = stream.getReader()
      const chunks: BlobPart[] = []
      let loaded = 0
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        chunks.push(value)
        loaded += value.byteLength
        onProgress?.({ loaded, total })
      }
      saveBlob(new Blob(chunks, { type: 'application/octet-stream' }), name)
    },
  })
}
