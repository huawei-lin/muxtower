import { AppWindow, Code, Download, Eye, Maximize2, Minimize2, PanelRight, RotateCw } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { CsvPreviewTable, HtmlPreviewFrame, PdfPreviewFrame } from '@/components/ui/file-preview-frame'
import { Spinner } from '@/components/ui/indicators'
import { ink, look } from '@/components/ui/intents'
import { Markdown } from '@/components/ui/markdown'
import { MarkdownLinkContext } from '@/components/ui/markdown-link'
import { PreviewPane } from '@/components/ui/preview-pane'
import { VideoPlayer } from '@/components/ui/video'
import { ZoomableImage } from '@/components/ui/zoomable-image'
import { ApiError } from '@/lib/api/client'
import { formatSize } from '@/lib/file-name'
import { saveBlob } from '@/lib/save-blob'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useObjectUrl } from '@/lib/use-object-url'
import { useSessionFile } from '../api/use-session-file'
import { DEFAULT_FILE_PREVIEW_STATE, filePreviewKey, useFilePreviewStore } from '../file-preview-store'

const MAX_PREVIEW_BYTES = 2 * 1024 * 1024
const BINARY_PROBE_BYTES = 8192
const MARKDOWN_EXTS = new Set(['md', 'markdown', 'mdx'])
const HTML_EXTS = new Set(['html', 'htm'])
const RASTER_IMAGE_TYPES: Record<string, string> = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  gif: 'image/gif',
  webp: 'image/webp',
  avif: 'image/avif',
}
const VIDEO_TYPES: Record<string, string> = {
  mp4: 'video/mp4',
  m4v: 'video/mp4',
  webm: 'video/webm',
  mov: 'video/quicktime',
  ogv: 'video/ogg',
}
const AUDIO_TYPES: Record<string, string> = {
  mp3: 'audio/mpeg',
  wav: 'audio/wav',
  ogg: 'audio/ogg',
  m4a: 'audio/mp4',
  flac: 'audio/flac',
  aac: 'audio/aac',
}

type Preview =
  | { kind: 'loading' }
  | { kind: 'markdown'; text: string }
  | { kind: 'html'; text: string }
  | { kind: 'svg'; text: string; dataUrl: string }
  | { kind: 'csv'; text: string; delimiter: ',' | '\t' }
  | { kind: 'text'; text: string }
  | { kind: 'image'; blob: Blob }
  | { kind: 'video'; blob: Blob }
  | { kind: 'audio'; blob: Blob }
  | { kind: 'pdf'; blob: Blob }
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

function typedBlob(bytes: Uint8Array, type: string): Blob {
  const copy = new Uint8Array(bytes.byteLength)
  copy.set(bytes)
  return new Blob([copy], { type })
}

function toBase64(bytes: Uint8Array): string {
  let binary = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return btoa(binary)
}

function formatJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}

/** Classifies raw bytes for safe in-app preview: images & SVG are zoomable, video & audio play inline, PDF
 *  embeds inline, HTML renders in an isolated sandbox iframe, Markdown renders as Markdown, CSV/TSV render as
 *  tables, JSON pretty-prints, other UTF-8 text/code renders as monospace, and binary/oversized files download. */
export function classifyFile(name: string, bytes: Uint8Array): Exclude<Preview, { kind: 'loading' }> {
  const ext = extOf(name)
  const imageType = RASTER_IMAGE_TYPES[ext]
  if (imageType) return { kind: 'image', blob: typedBlob(bytes, imageType) }
  const videoType = VIDEO_TYPES[ext]
  if (videoType) return { kind: 'video', blob: typedBlob(bytes, videoType) }
  const audioType = AUDIO_TYPES[ext]
  if (audioType) return { kind: 'audio', blob: typedBlob(bytes, audioType) }
  if (ext === 'pdf') return { kind: 'pdf', blob: typedBlob(bytes, 'application/pdf') }
  if (bytes.byteLength > MAX_PREVIEW_BYTES) return { kind: 'too-large' }
  const probeLen = Math.min(bytes.byteLength, BINARY_PROBE_BYTES)
  for (let i = 0; i < probeLen; i++) {
    if (bytes[i] === 0) return { kind: 'binary' }
  }
  try {
    const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
    if (MARKDOWN_EXTS.has(ext)) return { kind: 'markdown', text }
    if (HTML_EXTS.has(ext)) return { kind: 'html', text }
    if (ext === 'svg') return { kind: 'svg', text, dataUrl: `data:image/svg+xml;base64,${toBase64(bytes)}` }
    if (ext === 'csv') return { kind: 'csv', text, delimiter: ',' }
    if (ext === 'tsv') return { kind: 'csv', text, delimiter: '\t' }
    if (ext === 'json') return { kind: 'text', text: formatJson(text) }
    return { kind: 'text', text }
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

function ImagePreview({ blob, name, fullscreen }: { blob: Blob; name: string; fullscreen: boolean }) {
  const url = useObjectUrl(blob)
  if (!url) return null
  return <ZoomableImage src={url} alt={name} fullscreen={fullscreen} />
}

function VideoPreview({ blob, name, fullscreen }: { blob: Blob; name: string; fullscreen: boolean }) {
  const url = useObjectUrl(blob)
  if (!url) return null
  return (
    <div className="flex min-h-0 flex-1 items-center justify-center">
      <VideoPlayer
        src={url}
        label={name}
        className={fullscreen ? 'max-h-full' : 'max-h-[65dvh] group-data-[sized=true]/dialog:max-h-full'}
      />
    </div>
  )
}

function AudioPreview({ blob, name }: { blob: Blob; name: string }) {
  const url = useObjectUrl(blob)
  if (!url) return null
  return <audio src={url} controls aria-label={name} className="w-full" />
}

function PdfPreview({ blob, name, fullscreen }: { blob: Blob; name: string; fullscreen: boolean }) {
  const url = useObjectUrl(blob)
  if (!url) return null
  return <PdfPreviewFrame src={url} title={name} fullscreen={fullscreen} />
}

/** Decoded preview keyed by the cached `Blob` instance so returning to an open session tab renders Markdown,
 *  HTML, CSV, SVG, and text synchronously on the first frame without flashing a loading spinner. */
const decodedPreviewByBlob = new WeakMap<Blob, Exclude<Preview, { kind: 'loading' }>>()

function FilePreviewContent({
  daemonId,
  sessionId,
  sessionKey,
  path,
  openId,
  canDock,
  onClose,
}: {
  daemonId: string
  sessionId: string
  sessionKey: string
  path: string
  openId: number
  canDock: boolean
  onClose: () => void
}) {
  const name = useMemo(() => fileNameOf(path), [path])
  const query = useSessionFile(daemonId, sessionId, path, openId)
  const mode = useFilePreviewStore((s) => s.byKey[sessionKey]?.mode ?? DEFAULT_FILE_PREVIEW_STATE.mode)
  const fullscreen = useFilePreviewStore((s) => s.byKey[sessionKey]?.fullscreen ?? DEFAULT_FILE_PREVIEW_STATE.fullscreen)
  const showSource = useFilePreviewStore((s) => s.byKey[sessionKey]?.showSource ?? DEFAULT_FILE_PREVIEW_STATE.showSource)
  const paneWidth = useFilePreviewStore((s) => s.byKey[sessionKey]?.paneWidth ?? DEFAULT_FILE_PREVIEW_STATE.paneWidth)
  const scrollTop = useFilePreviewStore((s) => s.byKey[sessionKey]?.scrollTop ?? DEFAULT_FILE_PREVIEW_STATE.scrollTop)
  const setMode = useFilePreviewStore((s) => s.setMode)
  const setFullscreen = useFilePreviewStore((s) => s.setFullscreen)
  const setShowSource = useFilePreviewStore((s) => s.setShowSource)
  const setPaneWidth = useFilePreviewStore((s) => s.setPaneWidth)
  const setScrollTop = useFilePreviewStore((s) => s.setScrollTop)
  const [decoded, setDecoded] = useState<{ blob: Blob; preview: Exclude<Preview, { kind: 'loading' }> } | null>(() => {
    const cached = query.data ? decodedPreviewByBlob.get(query.data) : undefined
    return query.data && cached ? { blob: query.data, preview: cached } : null
  })

  useEffect(() => {
    const blob = query.data
    if (!blob || !name) return
    const cached = decodedPreviewByBlob.get(blob)
    if (cached) {
      setDecoded((prev) => (prev?.blob === blob ? prev : { blob, preview: cached }))
      return
    }
    let cancelled = false
    void blob.arrayBuffer().then((buffer) => {
      if (cancelled) return
      const classified = classifyFile(name, new Uint8Array(buffer))
      decodedPreviewByBlob.set(blob, classified)
      setDecoded({ blob, preview: classified })
    })
    return () => {
      cancelled = true
    }
  }, [query.data, name])

  const inPane = canDock && mode === 'pane'
  const preview: Preview = query.data
    ? decoded?.blob === query.data
      ? decoded.preview
      : (decodedPreviewByBlob.get(query.data) ?? { kind: 'loading' })
    : { kind: 'loading' }
  const failed = query.isError ? errorMessage(query.error) : null
  const description = query.data ? `${path} · ${formatSize(query.data.size)}` : path
  const fullscreenLabel = fullscreen ? 'Exit full screen' : 'Full screen'
  const hasSource = preview.kind === 'markdown' || preview.kind === 'html' || preview.kind === 'svg' || preview.kind === 'csv'
  const lockHeight =
    !showSource &&
    (preview.kind === 'html' || preview.kind === 'pdf' || preview.kind === 'image' || preview.kind === 'svg' || preview.kind === 'video')
  const frameFullscreen = !inPane && fullscreen

  const body = (
    <div className={`flex flex-col gap-3 px-4 pb-4 ${lockHeight ? 'h-full' : 'min-h-full'}`}>
      {query.data ? (
        <div className={`${look.rule.bottom} flex shrink-0 items-center justify-end gap-2 pb-2`}>
          {hasSource ? (
            <Button size="sm" variant="ghost" onClick={() => setShowSource(sessionKey, !showSource)}>
              {showSource ? <Eye aria-hidden /> : <Code aria-hidden />}
              {showSource ? 'Preview' : 'Source'}
            </Button>
          ) : null}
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
      ) : (
        <>
          {hasSource && showSource ? (
            <pre className={`${look.output} overflow-x-auto p-3 break-words whitespace-pre-wrap`}>{preview.text}</pre>
          ) : null}
          {preview.kind === 'markdown' ? (
            <div className={showSource ? 'hidden' : ink.body}>
              <MarkdownLinkContext.Provider value={null}>
                <Markdown>{preview.text}</Markdown>
              </MarkdownLinkContext.Provider>
            </div>
          ) : preview.kind === 'html' ? (
            <HtmlPreviewFrame html={preview.text} title={name} fullscreen={frameFullscreen} hidden={showSource} />
          ) : preview.kind === 'svg' ? (
            <ZoomableImage src={preview.dataUrl} alt={name} fullscreen={frameFullscreen} hidden={showSource} />
          ) : preview.kind === 'csv' ? (
            <div className={showSource ? 'hidden' : undefined}>
              <CsvPreviewTable text={preview.text} delimiter={preview.delimiter} />
            </div>
          ) : preview.kind === 'text' ? (
            <pre className={`${look.output} overflow-x-auto p-3 break-words whitespace-pre-wrap`}>{preview.text}</pre>
          ) : preview.kind === 'image' ? (
            <ImagePreview blob={preview.blob} name={name} fullscreen={frameFullscreen} />
          ) : preview.kind === 'video' ? (
            <VideoPreview blob={preview.blob} name={name} fullscreen={frameFullscreen} />
          ) : preview.kind === 'audio' ? (
            <AudioPreview blob={preview.blob} name={name} />
          ) : preview.kind === 'pdf' ? (
            <PdfPreview blob={preview.blob} name={name} fullscreen={frameFullscreen} />
          ) : (
            <p className={`${ink.quiet} py-4`}>
              {preview.kind === 'too-large'
                ? 'This file is too large to preview inline. Use Download to open it locally.'
                : 'Binary file — use Download to open it locally.'}
            </p>
          )}
        </>
      )}
    </div>
  )

  if (inPane) {
    return (
      <PreviewPane
        title={name || 'File'}
        description={description}
        width={paneWidth}
        onWidthChange={(width) => setPaneWidth(sessionKey, width)}
        scrollTop={scrollTop}
        scrollReady={!query.isPending && preview.kind !== 'loading'}
        onScrollTopChange={(top) => setScrollTop(sessionKey, top)}
        onClose={onClose}
        headerActions={
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Open in window"
            title="Open in window"
            onClick={() => setMode(sessionKey, 'window')}
          >
            <AppWindow aria-hidden />
          </Button>
        }
      >
        {body}
      </PreviewPane>
    )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        fill
        resizable
        fullscreen={fullscreen}
        title={name || 'File'}
        description={description}
        className="sm:max-w-3xl"
        headerActions={
          <>
            {canDock ? (
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label="Dock to side"
                title="Dock to side"
                onClick={() => {
                  setFullscreen(sessionKey, false)
                  setMode(sessionKey, 'pane')
                }}
              >
                <PanelRight aria-hidden />
              </Button>
            ) : null}
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label={fullscreenLabel}
              aria-pressed={fullscreen}
              title={fullscreenLabel}
              onClick={() => setFullscreen(sessionKey, !fullscreen)}
            >
              {fullscreen ? <Minimize2 aria-hidden /> : <Maximize2 aria-hidden />}
            </Button>
          </>
        }
      >
        {body}
      </DialogContent>
    </Dialog>
  )
}

/** In-app preview for a local file linked in a session's conversation: docks in a resizable right sidebar on
 *  desktop so you can read artifacts alongside the conversation, with a one-click toggle to pop out into a
 *  freely resizable window (with fullscreen) or dock back. On narrow screens it opens directly as a dialog. */
export function FilePreviewDialog({
  daemonId,
  sessionId,
  path,
  onClose,
  dockable = true,
}: {
  daemonId: string
  sessionId: string
  path: string | null
  onClose: () => void
  dockable?: boolean
}) {
  const wide = useMediaQuery(SPLIT_QUERY)
  const sessionKey = filePreviewKey(daemonId, sessionId)
  const openId = useFilePreviewStore((s) => s.byKey[sessionKey]?.openId ?? 0)
  if (path === null) return null
  return (
    <FilePreviewContent
      key={`${sessionKey}:${path}:${openId}`}
      daemonId={daemonId}
      sessionId={sessionId}
      sessionKey={sessionKey}
      path={path}
      openId={openId}
      canDock={dockable && wide}
      onClose={onClose}
    />
  )
}
