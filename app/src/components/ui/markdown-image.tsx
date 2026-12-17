import { ImageOff } from 'lucide-react'
import { createContext, useContext, useState, type ComponentProps, type ReactElement } from 'react'
import { ImageViewer } from './image-viewer'
import { focusRing } from './styles'

/** Normalizes a Markdown image `src` to a local path when it is a local path or `file:///` URI; null for web/data URLs. */
export function localImagePath(src: string): string | null {
  const trimmed = src.trim()
  if (!trimmed) return null
  if (trimmed.slice(0, 8).toLowerCase() === 'file:///') {
    const path = trimmed.slice(7)
    return path.includes(':') ? null : path
  }
  return trimmed.includes(':') ? null : trimmed
}

const MARKDOWN_IMAGE = /!\[[^[\]\n]*\]\(\s*<?([^()\s<>]+)>?(?:\s+"[^"]*")?\s*\)/g

/** Local image/video paths embedded via Markdown `![alt](path)` in `text` (used to avoid duplicating them under a reply). */
export function inlineMarkdownImagePaths(text: string | null | undefined): Set<string> {
  const paths = new Set<string>()
  if (!text || !text.includes('![')) return paths
  for (const match of text.matchAll(MARKDOWN_IMAGE)) {
    const path = localImagePath(match[1] ?? '')
    if (path) paths.add(path)
  }
  return paths
}

/** Resolves a Markdown image (`![alt](src)`) inside a conversation (e.g., an authenticated daemon media file).
 *  Returning `null` falls through to the default external/fallback renderer. */
export type MarkdownImageRenderer = (props: { src: string; alt: string; title?: string }) => ReactElement | null

/** Optional override for Markdown images, read dynamically so `Markdown` still caches parsed elements by text. */
export const MarkdownImageContext = createContext<MarkdownImageRenderer | null>(null)

function baseName(src: string): string {
  const clean = src.split(/[?#]/)[0] ?? src
  return clean.split('/').filter(Boolean).pop() ?? src
}

/** An external `http(s)` image in Markdown: bounded, lazy-loaded, clickable to zoom in `ImageViewer`, and
 *  replaced with a quiet fallback badge if it fails to load. Uses inline elements so it is valid inside `<p>`. */
function ExternalImage({ src, alt, title }: { src: string; alt: string; title?: string }) {
  const [failed, setFailed] = useState(false)
  const [open, setOpen] = useState(false)
  const label = alt || baseName(src)
  if (failed)
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface-muted px-2.5 py-1.5 text-xs text-fg-muted">
        <ImageOff className="size-4 shrink-0" aria-hidden />
        <span className="truncate">{label}</span>
      </span>
    )
  return (
    <>
      <button
        type="button"
        title={title ?? label}
        onClick={() => setOpen(true)}
        className={`inline-flex max-w-full overflow-hidden rounded-md border border-border bg-surface-muted ${focusRing}`}
      >
        <img
          src={src}
          alt={label}
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
          className="block max-h-80 max-w-full object-contain"
        />
      </button>
      <ImageViewer
        count={1}
        index={open ? 0 : null}
        onIndexChange={() => undefined}
        onClose={() => setOpen(false)}
        title={() => label}
        description={() => title}
        slide={() => <img src={src} alt={label} referrerPolicy="no-referrer" draggable={false} />}
      />
    </>
  )
}

/** Markdown `<img>` element: delegates local session paths to `MarkdownImageContext`, shows a quiet fallback
 *  for unresolved local paths (never a broken 404 against the web app), and wraps external images with zoom. */
export function MarkdownImg({ node: _node, src, alt, title }: ComponentProps<'img'> & { node?: unknown }) {
  const renderImage = useContext(MarkdownImageContext)
  const href = typeof src === 'string' ? src.trim() : ''
  const label = typeof alt === 'string' ? alt : ''
  if (!href) return null
  const custom = renderImage?.({ src: href, alt: label, title })
  if (custom) return custom
  if (localImagePath(href) !== null)
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface-muted px-2.5 py-1.5 text-xs text-fg-muted">
        <ImageOff className="size-4 shrink-0" aria-hidden />
        <span className="truncate">{label || baseName(href)}</span>
      </span>
    )
  return <ExternalImage src={href} alt={label} title={title} />
}
