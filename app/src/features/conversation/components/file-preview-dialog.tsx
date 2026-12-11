import { Download, RotateCw } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { Spinner } from '@/components/ui/indicators'
import { ink, look } from '@/components/ui/intents'
import { Markdown } from '@/components/ui/markdown'
import { MarkdownLinkContext } from '@/components/ui/markdown-link'
import { ApiError } from '@/lib/api/client'
import { formatSize } from '@/lib/file-name'
import { saveBlob } from '@/lib/save-blob'
import { useObjectUrl } from '@/lib/use-object-url'
import { useSessionFile } from '../api/use-session-file'

const MAX_PREVIEW_BYTES = 2 * 1024 * 1024
const BINARY_PROBE_BYTES = 8192
const MARKDOWN_EXTS = new Set(['md', 'markdown', 'mdx'])
const RASTER_IMAGE_TYPES: Record<string, string> = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  gif: 'image/gif',
  webp: 'image/webp',
  avif: 'image/avif',
}

type Preview =
  | { kind: 'loading' }
  | { kind: 'markdown'; text: string }
  | { kind: 'text'; text: string }
  | { kind: 'image'; blob: Blob }
  | { kind: 'too-large' }
  | { kind: 'binary' }

function fileNameOf(path: string): string {
  const clean = path.replace(/\/+$/, '')
  return clean.split('/').pop() || path
}

function extOf(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : ''
}

/** Classifies raw bytes for safe in-app preview: Markdown renders as Markdown, valid UTF-8 text/code without
 *  NUL bytes renders as plain monospace text, raster images show inline, and binary/oversized files offer
 *  download only. */
export function classifyFile(name: string, bytes: Uint8Array): Exclude<Preview, { kind: 'loading' }> {
  const ext = extOf(name)
  const imageType = RASTER_IMAGE_TYPES[ext]
  if (imageType) {
    const copy = new Uint8Array(bytes.byteLength)
    copy.set(bytes)
    return { kind: 'image', blob: new Blob([copy], { type: imageType }) }
  }
  if (bytes.byteLength > MAX_PREVIEW_BYTES) return { kind: 'too-large' }
  const probeLen = Math.min(bytes.byteLength, BINARY_PROBE_BYTES)
  for (let i = 0; i < probeLen; i++) {
    if (bytes[i] === 0) return { kind: 'binary' }
  }
  try {
    const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
    return MARKDOWN_EXTS.has(ext) ? { kind: 'markdown', text } : { kind: 'text', text }
  } catch {
    return { kind: 'binary' }
  }
}

function errorMessage(error: unknown): { message: string; retryable: boolean } {
  if (error instanceof ApiError) {
    if (error.status === 410) return { message: 'This file is no longer there.', retryable: false }
    if (error.status === 413) return { message: 'This file is too large to open (over 25 MB).', retryable: false }
    if (error.status === 404) return { message: 'This file could not be opened from this session.', retryable: false }
    if (error.status === 400) return { message: error.message || 'This file cannot be read.', retryable: false }
    if (error.status === 409) {
      return {
        message: error.message || "The session's machine cannot be reached right now.",
        retryable: true,
      }
    }
    return { message: error.message || 'Could not load this file.', retryable: true }
  }
  return { message: error instanceof Error ? error.message : 'Could not load this file.', retryable: true }
}

function ImagePreview({ blob, name }: { blob: Blob; name: string }) {
  const url = useObjectUrl(blob)
  if (!url) return null
  return (
    <div className="flex justify-center">
      <img src={url} alt={name} className={`${look.frame} max-h-[70dvh] max-w-full object-contain`} />
    </div>
  )
}

/** In-app preview dialog for a local file linked in a session's conversation (`.md` rendered as Markdown,
 *  other text/code shown as plain text, with a Download action). */
export function FilePreviewDialog({
  daemonId,
  sessionId,
  path,
  onClose,
}: {
  daemonId: string
  sessionId: string
  path: string | null
  onClose: () => void
}) {
  const name = useMemo(() => (path ? fileNameOf(path) : ''), [path])
  const query = useSessionFile(daemonId, sessionId, path)
  const [decoded, setDecoded] = useState<{ blob: Blob; preview: Exclude<Preview, { kind: 'loading' }> } | null>(null)

  useEffect(() => {
    const blob = query.data
    if (!blob || !name) return
    let cancelled = false
    void blob.arrayBuffer().then((buffer) => {
      if (cancelled) return
      setDecoded({ blob, preview: classifyFile(name, new Uint8Array(buffer)) })
    })
    return () => {
      cancelled = true
    }
  }, [query.data, name])

  const preview: Preview = query.data && decoded?.blob === query.data ? decoded.preview : { kind: 'loading' }
  const failed = query.isError ? errorMessage(query.error) : null
  const description = path ? (query.data ? `${path} · ${formatSize(query.data.size)}` : path) : undefined

  return (
    <Dialog open={path !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent fill title={name || 'File'} description={description} className="sm:max-w-3xl">
        <div className="flex min-h-full flex-col gap-3 px-4 pb-4">
          {query.data ? (
            <div className={`${look.rule.bottom} flex items-center justify-end pb-2`}>
              <Button size="sm" variant="secondary" onClick={() => saveBlob(query.data, name)}>
                <Download aria-hidden /> Download
              </Button>
            </div>
          ) : null}
          {failed ? (
            <div className="flex flex-col items-start gap-2 py-4">
              <p className={ink.noteDanger}>{failed.message}</p>
              {failed.retryable ? (
                <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>
                  <RotateCw aria-hidden /> Retry
                </Button>
              ) : null}
            </div>
          ) : query.isPending || preview.kind === 'loading' ? (
            <div className="flex items-center gap-2 py-6">
              <Spinner />
              <span className={ink.quiet}>Loading file…</span>
            </div>
          ) : preview.kind === 'markdown' ? (
            <div className={ink.body}>
              <MarkdownLinkContext.Provider value={null}>
                <Markdown>{preview.text}</Markdown>
              </MarkdownLinkContext.Provider>
            </div>
          ) : preview.kind === 'text' ? (
            <pre className={`${look.output} overflow-x-auto p-3 break-words whitespace-pre-wrap`}>{preview.text}</pre>
          ) : preview.kind === 'image' ? (
            <ImagePreview blob={preview.blob} name={name} />
          ) : (
            <p className={`${ink.quiet} py-4`}>
              {preview.kind === 'too-large'
                ? 'This file is too large to preview inline. Use Download to open it locally.'
                : 'Binary file — use Download to open it locally.'}
            </p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
