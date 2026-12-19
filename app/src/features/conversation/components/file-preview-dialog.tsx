import { AppWindow, Code, Download, Eye, Maximize2, Minimize2, PanelRight, RotateCw } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { FileCard } from '@/components/ui/file-card'
import { CsvPreviewTable, HtmlPreviewFrame, PdfPreviewFrame, TextLinesPreview } from '@/components/ui/file-preview-frame'
import { Spinner } from '@/components/ui/indicators'
import { ink, look } from '@/components/ui/intents'
import { Markdown } from '@/components/ui/markdown'
import { MarkdownLinkContext, resolveRelativePath, slugifyHeading, type MarkdownLinkHandler } from '@/components/ui/markdown-link'
import { PreviewPane } from '@/components/ui/preview-pane'
import { VideoPlayer } from '@/components/ui/video'
import { ZoomableImage } from '@/components/ui/zoomable-image'
import { ApiError } from '@/lib/api/client'
import { formatSize, splitName } from '@/lib/file-name'
import { saveBlob } from '@/lib/save-blob'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useObjectUrl } from '@/lib/use-object-url'
import { type DownloadProgress, useDownloadSessionFile, useSessionFile } from '../api/use-session-file'
import { DEFAULT_FILE_PREVIEW_STATE, filePreviewKey, useFilePreviewStore, type FilePreviewLocation } from '../file-preview-store'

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
    if (error.status === 413) return { message: 'This file is too large to download (over 25 MB).', retryable: false }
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

const HIGHLIGHT_MS = 2200

/** Finds matching DOM element(s) inside a rendered preview for a `#L5-L42` line range or `#heading` anchor. */
function findLocationElements(container: HTMLElement, location: FilePreviewLocation): HTMLElement[] {
  if (location.anchor) {
    const headings = Array.from(container.querySelectorAll<HTMLElement>('[data-heading]'))
    const raw = location.anchor.trim().toLowerCase()
    const slug = slugifyHeading(location.anchor)
    const exact = headings.find((el) => (el.dataset.heading ?? '') === slug)
    if (exact) return [exact]
    if (slug) {
      const prefix = headings.find((el) => {
        const h = el.dataset.heading ?? ''
        return h.startsWith(`${slug}-`) || h.startsWith(slug)
      })
      if (prefix) return [prefix]
    }
    const textMatch = headings.find((el) => (el.textContent ?? '').toLowerCase().includes(raw))
    if (textMatch) return [textMatch]
    const sectionNum = raw.match(/\d+(?:\.\d+)+/)?.[0]
    if (sectionNum) {
      const byNum = headings.find((el) => (el.textContent ?? '').includes(sectionNum))
      if (byNum) return [byNum]
    }
    return []
  }

  if (location.line !== undefined) {
    const startTarget = location.line
    const endTarget = location.endLine ?? location.line
    const nodes = Array.from(container.querySelectorAll<HTMLElement>('[data-line]'))
    if (nodes.length === 0) return []
    const overlapping = nodes.filter((el) => {
      const s = Number(el.dataset.line)
      const e = Number(el.dataset.lineEnd ?? el.dataset.line)
      return s <= endTarget && e >= startTarget
    })
    if (overlapping.length > 0) return overlapping
    const firstAfter = nodes.find((el) => Number(el.dataset.line) >= startTarget)
    if (firstAfter) return [firstAfter]
    return [nodes[nodes.length - 1]!]
  }

  return []
}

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
  const download = useDownloadSessionFile(daemonId, sessionId)
  const [downloadProgress, setDownloadProgress] = useState<DownloadProgress | null>(null)
  const loadedBlob = query.data?.kind === 'blob' ? query.data.blob : null
  const oversized = query.data?.kind === 'too-large' ? query.data : null
  const mode = useFilePreviewStore((s) => s.byKey[sessionKey]?.mode ?? DEFAULT_FILE_PREVIEW_STATE.mode)
  const fullscreen = useFilePreviewStore((s) => s.byKey[sessionKey]?.fullscreen ?? DEFAULT_FILE_PREVIEW_STATE.fullscreen)
  const showSource = useFilePreviewStore((s) => s.byKey[sessionKey]?.showSource ?? DEFAULT_FILE_PREVIEW_STATE.showSource)
  const paneWidth = useFilePreviewStore((s) => s.byKey[sessionKey]?.paneWidth ?? DEFAULT_FILE_PREVIEW_STATE.paneWidth)
  const scrollTop = useFilePreviewStore((s) => s.byKey[sessionKey]?.scrollTop ?? DEFAULT_FILE_PREVIEW_STATE.scrollTop)
  const location = useFilePreviewStore((s) => s.byKey[sessionKey]?.location ?? null)
  const openFile = useFilePreviewStore((s) => s.open)
  const clearLocation = useFilePreviewStore((s) => s.clearLocation)
  const setMode = useFilePreviewStore((s) => s.setMode)
  const setFullscreen = useFilePreviewStore((s) => s.setFullscreen)
  const setShowSource = useFilePreviewStore((s) => s.setShowSource)
  const setPaneWidth = useFilePreviewStore((s) => s.setPaneWidth)
  const setScrollTop = useFilePreviewStore((s) => s.setScrollTop)
  const bodyRootRef = useRef<HTMLDivElement>(null)
  const highlightCleanupRef = useRef<(() => void) | null>(null)
  useEffect(() => () => highlightCleanupRef.current?.(), [])
  const [decoded, setDecoded] = useState<{ blob: Blob; preview: Exclude<Preview, { kind: 'loading' }> } | null>(() => {
    const cached = loadedBlob ? decodedPreviewByBlob.get(loadedBlob) : undefined
    return loadedBlob && cached ? { blob: loadedBlob, preview: cached } : null
  })

  useEffect(() => {
    if (!loadedBlob || !name) return
    const cached = decodedPreviewByBlob.get(loadedBlob)
    if (cached) {
      setDecoded((prev) => (prev?.blob === loadedBlob ? prev : { blob: loadedBlob, preview: cached }))
      return
    }
    let cancelled = false
    void loadedBlob.arrayBuffer().then((buffer) => {
      if (cancelled) return
      const classified = classifyFile(name, new Uint8Array(buffer))
      decodedPreviewByBlob.set(loadedBlob, classified)
      setDecoded({ blob: loadedBlob, preview: classified })
    })
    return () => {
      cancelled = true
    }
  }, [loadedBlob, name])

  const inPane = canDock && mode === 'pane'
  const preview: Preview = loadedBlob
    ? decoded?.blob === loadedBlob
      ? decoded.preview
      : (decodedPreviewByBlob.get(loadedBlob) ?? { kind: 'loading' })
    : oversized
      ? { kind: 'too-large' }
      : { kind: 'loading' }
  const failed = query.isError ? errorMessage(query.error) : null
  const downloadFailed = download.isError ? errorMessage(download.error) : null
  const fileSize = loadedBlob ? loadedBlob.size : (oversized?.size ?? null)
  const description = fileSize !== null ? `${path} · ${formatSize(fileSize)}` : path
  const limitMb = oversized?.maxBytes ? Math.round(oversized.maxBytes / (1024 * 1024)) : 25
  const oversizedDetail = download.isPending
    ? downloadProgress
      ? downloadProgress.total
        ? `Downloading… ${formatSize(downloadProgress.loaded)} / ${formatSize(downloadProgress.total)}`
        : `Downloading… ${formatSize(downloadProgress.loaded)}`
      : 'Downloading…'
    : downloadFailed
      ? downloadFailed.message
      : oversized?.size !== null && oversized?.size !== undefined
        ? formatSize(oversized.size)
        : `Over ${limitMb} MB`
  const handleOversizedDownload = () => {
    setDownloadProgress(null)
    download.mutate({ path, name, onProgress: setDownloadProgress }, { onSettled: () => setDownloadProgress(null) })
  }
  const fullscreenLabel = fullscreen ? 'Exit full screen' : 'Full screen'
  const hasSource = preview.kind === 'markdown' || preview.kind === 'html' || preview.kind === 'svg' || preview.kind === 'csv'
  const lockHeight =
    !showSource &&
    (preview.kind === 'html' || preview.kind === 'pdf' || preview.kind === 'image' || preview.kind === 'svg' || preview.kind === 'video')
  const frameFullscreen = !inPane && fullscreen

  const handleInternalLink = useCallback<MarkdownLinkHandler>(
    (target) => {
      const nextPath = target.path ? resolveRelativePath(path, target.path) : path
      openFile(sessionKey, { path: nextPath, line: target.line, endLine: target.endLine, anchor: target.anchor })
    },
    [openFile, path, sessionKey],
  )

  useEffect(() => {
    if (!location || query.isPending || preview.kind === 'loading') return
    const root = bodyRootRef.current
    if (!root) return
    const scope = root.querySelector<HTMLElement>(showSource ? '[data-preview-source="true"]' : '[data-preview-rendered="true"]') ?? root
    const matches = findLocationElements(scope, location)
    clearLocation(sessionKey)
    if (matches.length === 0) return
    const first = matches[0]!
    const scroller = root.closest<HTMLElement>('[data-preview-scroll="true"]')
    if (scroller) {
      const top = Math.max(
        0,
        Math.round(first.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop - 16),
      )
      scroller.scrollTop = top
      setScrollTop(sessionKey, top)
    } else {
      first.scrollIntoView?.({ block: 'start' })
    }
    highlightCleanupRef.current?.()
    for (const el of matches) el.dataset.previewHighlight = 'true'
    const timer = window.setTimeout(() => {
      for (const el of matches) delete el.dataset.previewHighlight
      highlightCleanupRef.current = null
    }, HIGHLIGHT_MS)
    highlightCleanupRef.current = () => {
      window.clearTimeout(timer)
      for (const el of matches) delete el.dataset.previewHighlight
      highlightCleanupRef.current = null
    }
  }, [location, query.isPending, preview.kind, showSource, clearLocation, sessionKey, setScrollTop])

  const body = (
    <div ref={bodyRootRef} className={`flex flex-col gap-3 px-4 pb-4 ${lockHeight ? 'h-full' : 'min-h-full'}`}>
      {loadedBlob ? (
        <div className={`${look.rule.bottom} flex shrink-0 items-center justify-end gap-2 pb-2`}>
          {hasSource ? (
            <Button size="sm" variant="ghost" onClick={() => setShowSource(sessionKey, !showSource)}>
              {showSource ? <Eye aria-hidden /> : <Code aria-hidden />}
              {showSource ? 'Preview' : 'Source'}
            </Button>
          ) : null}
          <Button size="sm" variant="secondary" onClick={() => saveBlob(loadedBlob, name)}>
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
            <div data-preview-source="true">
              <TextLinesPreview text={preview.text} />
            </div>
          ) : null}
          {preview.kind === 'markdown' ? (
            <div data-preview-rendered="true" className={showSource ? 'hidden' : ink.body}>
              <MarkdownLinkContext.Provider value={handleInternalLink}>
                <Markdown>{preview.text}</Markdown>
              </MarkdownLinkContext.Provider>
            </div>
          ) : preview.kind === 'html' ? (
            <HtmlPreviewFrame html={preview.text} title={name} fullscreen={frameFullscreen} hidden={showSource} />
          ) : preview.kind === 'svg' ? (
            <ZoomableImage src={preview.dataUrl} alt={name} fullscreen={frameFullscreen} hidden={showSource} />
          ) : preview.kind === 'csv' ? (
            <div data-preview-rendered="true" className={showSource ? 'hidden' : undefined}>
              <CsvPreviewTable text={preview.text} delimiter={preview.delimiter} />
            </div>
          ) : preview.kind === 'text' ? (
            <div data-preview-rendered="true">
              <TextLinesPreview text={preview.text} />
            </div>
          ) : preview.kind === 'image' ? (
            <ImagePreview blob={preview.blob} name={name} fullscreen={frameFullscreen} />
          ) : preview.kind === 'video' ? (
            <VideoPreview blob={preview.blob} name={name} fullscreen={frameFullscreen} />
          ) : preview.kind === 'audio' ? (
            <AudioPreview blob={preview.blob} name={name} />
          ) : preview.kind === 'pdf' ? (
            <PdfPreview blob={preview.blob} name={name} fullscreen={frameFullscreen} />
          ) : oversized ? (
            <div className="flex flex-col items-start gap-3 py-4">
              <p className={ink.quiet}>This file is too large to preview inline (over {limitMb} MB). Download it to open locally.</p>
              <FileCard
                name={name}
                {...splitName(name)}
                detail={oversizedDetail}
                tone={downloadFailed ? 'danger' : 'muted'}
                action={
                  <Button size="sm" variant="secondary" disabled={download.isPending} onClick={handleOversizedDownload}>
                    {download.isPending ? <Spinner /> : <Download aria-hidden />}
                    {download.isPending ? 'Downloading…' : downloadFailed ? 'Retry' : 'Download'}
                  </Button>
                }
              />
            </div>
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
