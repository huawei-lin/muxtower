import { saveBlob } from '@/lib/save-blob'

const MIME_EXT: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/webp': 'webp',
  'image/gif': 'gif',
  'image/avif': 'avif',
  'image/svg+xml': 'svg',
}

const KNOWN_EXT = /\.(?:png|jpe?g|webp|gif|avif|svg|bmp|ico)$/i

export interface PreparedImage {
  file: File | null
  fallbackUrl: string | null
  filename: string
}

/** Builds a safe download filename with a matching image extension when `title` lacks one. */
export function imageFilename(title: string, mimeType?: string): string {
  const cleaned = title
    .trim()
    .replace(/[/\\:*?"<>|]+/g, '-')
    .replace(/^\.+/, '')
  const base = cleaned || 'image'
  if (KNOWN_EXT.test(base)) return base
  const mime = mimeType?.split(';')[0]?.trim().toLowerCase() ?? ''
  const ext = MIME_EXT[mime]
  return ext ? `${base}.${ext}` : base
}

/** Whether the browser is an Apple touch device where Web Share saves images directly into Photos. */
function isAppleTouch(): boolean {
  if (typeof navigator === 'undefined') return false
  return navigator.maxTouchPoints > 0 && /iPhone|iPad|iPod|Macintosh/i.test(navigator.userAgent)
}

/** Extracts the visible image or SVG from `stage` ahead of a tap so `navigator.share` can run synchronously. */
export async function prepareStageImage(stage: HTMLElement | null, title: string): Promise<PreparedImage | null> {
  if (!stage) return null
  const img = stage.querySelector('img')
  if (img?.src) {
    const label = title || img.alt || 'image'
    try {
      const response = await fetch(img.src)
      const blob = await response.blob()
      const type = blob.type || 'image/png'
      const filename = imageFilename(label, type)
      return { file: new File([blob], filename, { type }), fallbackUrl: img.src, filename }
    } catch {
      return { file: null, fallbackUrl: img.src, filename: imageFilename(label) }
    }
  }
  const svg = stage.querySelector('svg')
  if (svg && !stage.querySelector('video')) {
    const xml = new XMLSerializer().serializeToString(svg)
    const blob = new Blob([xml], { type: 'image/svg+xml;charset=utf-8' })
    const filename = imageFilename(title || 'diagram', 'image/svg+xml')
    return { file: new File([blob], filename, { type: 'image/svg+xml' }), fallbackUrl: null, filename }
  }
  return null
}

/** Saves a prepared image: iOS/iPadOS opens the native Share Sheet ("Save Image" to Photos), others download. */
export async function savePreparedImage(prepared: PreparedImage): Promise<void> {
  if (prepared.file) {
    const canShare =
      isAppleTouch() && typeof navigator.share === 'function' && (!navigator.canShare || navigator.canShare({ files: [prepared.file] }))
    if (canShare) {
      try {
        await navigator.share({ files: [prepared.file] })
        return
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return
      }
    }
    saveBlob(prepared.file, prepared.filename)
    return
  }
  if (prepared.fallbackUrl) {
    const link = document.createElement('a')
    link.href = prepared.fallbackUrl
    link.download = prepared.filename
    link.target = '_blank'
    link.rel = 'noopener noreferrer'
    document.body.append(link)
    link.click()
    link.remove()
  }
}
