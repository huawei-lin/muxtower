import type { ConversationItem, MediaRef, SharedFile } from '@/lib/api/types'
import { mediaKind, type MediaKind } from '@/lib/media'

/** One thing the conversation's gallery shows large, a picture or a video: a file an item names
 *  (`ConversationItem.media`, `from: 'file'`, by its path as written), an image inside a tool's result
 *  (`from: 'inline'`, by its item and place), one an agent shared (`ConversationItem.shared`), or, from a
 *  daemon too old to list `media`, an image by its absolute path (`ConversationItem.images`, `from: 'path'`).
 *  `key` is what a thumbnail opens it by. */
export type GalleryMedia = { key: string; kind: MediaKind; name: string; description?: string } & (
  | { from: 'path'; path: string }
  | { from: 'file'; path: string }
  | { from: 'inline'; seq: number; index: number }
  | { from: 'shared'; file: SharedFile }
)

const baseName = (path: string) => path.split('/').pop() ?? path

const IMAGE_READ_TOOLS = new Set(['Read', 'read_file', 'view_image'])

function normMediaPath(path: string): string {
  let p = path.trim()
  if (p.slice(0, 8).toLowerCase() === 'file:///') p = p.slice(7)
  while (p.startsWith('./')) p = p.slice(2)
  return p
}

function isAbsoluteMediaPath(path: string): boolean {
  const p = normMediaPath(path)
  return p.startsWith('/') || p.startsWith('~/')
}

/** Whether two local media paths refer to the same file (exact match after normalization, or a relative path
 *  that matches the trailing path segments of an absolute/`~/` path). */
export function sameMediaPath(a: string, b: string): boolean {
  const na = normMediaPath(a)
  const nb = normMediaPath(b)
  if (na === nb) return true
  const aAbs = na.startsWith('/') || na.startsWith('~/')
  const bAbs = nb.startsWith('/') || nb.startsWith('~/')
  if (aAbs !== bAbs) {
    const abs = aAbs ? na : nb
    const rel = aAbs ? nb : na
    if (rel && abs.endsWith(`/${rel}`)) return true
  }
  return false
}

/** Whether `path` matches any path in `targets` (exact or via `sameMediaPath`). */
export function mediaPathMatches(path: string, targets: ReadonlySet<string>): boolean {
  if (targets.has(path)) return true
  for (const target of targets) if (sameMediaPath(path, target)) return true
  return false
}

/** Deduplicates media entries in order, collapsing equivalent local paths (preferring the absolute/`~/` path). */
export function dedupeMedia(list: GalleryMedia[]): GalleryMedia[] {
  const out: GalleryMedia[] = []
  const byKey = new Set<string>()
  for (const item of list) {
    if (byKey.has(item.key)) continue
    if (item.from === 'file' || item.from === 'path') {
      const idx = out.findIndex((m) => (m.from === 'file' || m.from === 'path') && sameMediaPath(m.path, item.path))
      if (idx >= 0) {
        const prev = out[idx]!
        if ((prev.from === 'file' || prev.from === 'path') && isAbsoluteMediaPath(item.path) && !isAbsoluteMediaPath(prev.path)) {
          byKey.delete(prev.key)
          byKey.add(item.key)
          out[idx] = item
        }
        continue
      }
    }
    byKey.add(item.key)
    out.push(item)
  }
  return out
}

/** Local file paths shown by a conversation item (used to avoid repeating a tool run's images on the next reply). */
export function itemMediaPaths(item: ConversationItem): Set<string> {
  const paths = new Set<string>()
  for (const m of itemMedia(item)) if (m.from === 'file' || m.from === 'path') paths.add(m.path)
  return paths
}

/** Whether a tool call's inline image is already shown by one of `skipPaths` (e.g. `Read` / `view_image` on a
 *  path the immediately following reply shows). */
export function toolInlineDuplicates(tool: ConversationItem, skipPaths: ReadonlySet<string>): boolean {
  if (!skipPaths.size || !tool.tool_name || !IMAGE_READ_TOOLS.has(tool.tool_name) || !tool.text) return false
  for (const target of skipPaths) {
    const clean = normMediaPath(target)
    if (clean && tool.text.includes(clean)) return true
  }
  return false
}

export const pathMedia = (path: string): GalleryMedia => ({
  key: path,
  from: 'path',
  path,
  kind: mediaKind(path) ?? 'image', // the daemon names only pictures (and videos) in `images`
  name: baseName(path),
  description: path,
})

/** A media reference of item `seq` as a gallery item; none for one the daemon sent half of. */
export function refMedia(seq: number, ref: MediaRef, itemKind?: ConversationItem['kind']): GalleryMedia | null {
  const kind: MediaKind = ref.kind === 'video' ? 'video' : 'image'
  if (ref.source === 'file' && ref.path)
    return { key: `file:${ref.path}`, from: 'file', path: ref.path, kind, name: baseName(ref.path), description: ref.path }
  if (ref.source === 'inline' && typeof ref.index === 'number')
    return {
      key: `inline:${seq}:${ref.index}`,
      from: 'inline',
      seq,
      index: ref.index,
      kind,
      name: itemKind === 'prompt' ? `Image ${ref.index + 1}` : `Image ${ref.index + 1} of a tool's result`,
    }
  return null
}

/** What an item shows under it: its `media`, or, from a daemon too old to send them, its `images`. */
export function itemMedia(item: ConversationItem): GalleryMedia[] {
  const refs = item.media ?? []
  if (refs.length) return refs.flatMap((ref) => refMedia(item.seq, ref, item.kind) ?? [])
  return (item.images ?? []).map(pathMedia)
}

/** A shared file as a gallery item, if it is a picture or a video the browser shows. */
export function sharedMedia(file: SharedFile): GalleryMedia | null {
  const kind = mediaKind(file.name, file.media_type)
  return kind ? { key: `shared:${file.id}`, from: 'shared', file, kind, name: file.name, description: file.caption ?? undefined } : null
}

/** The daemon no longer keeps it (`expires_at` passed): the item stays, the file is gone. */
export const isExpired = (file: SharedFile, now = Date.now()) => Date.parse(file.expires_at) <= now

/** Every picture and video a conversation shows, in its order, each once: what its items show and the files
 *  its agent shared (not those already expired; those that cannot show go once known: `withoutKeys`). */
export function conversationMedia(items: ConversationItem[], now = Date.now()): GalleryMedia[] {
  const collected: GalleryMedia[] = []
  for (let i = 0; i < items.length; i++) {
    const item = items[i]!
    let nextReplyPaths: Set<string> | undefined
    if (item.kind === 'tool' && item.tool_name && IMAGE_READ_TOOLS.has(item.tool_name)) {
      for (let j = i + 1; j < items.length; j++) {
        const later = items[j]!
        if (later.kind === 'tool') continue
        if (later.kind === 'reply') nextReplyPaths = itemMediaPaths(later)
        break
      }
    }
    const skipInline = nextReplyPaths ? toolInlineDuplicates(item, nextReplyPaths) : false
    for (const media of itemMedia(item)) {
      if (media.from === 'inline' && skipInline) continue
      collected.push(media)
    }
    if (item.kind === 'shared' && item.shared && !isExpired(item.shared, now)) {
      const media = sharedMedia(item.shared)
      if (media) collected.push(media)
    }
  }
  return dedupeMedia(collected)
}

/** The gallery without what cannot show (`unshown`, by key: gone, too large, not media, its machine away):
 *  the viewer counts only what it can show. */
export function withoutKeys(media: GalleryMedia[], unshown: ReadonlySet<string>): GalleryMedia[] {
  return unshown.size ? media.filter((m) => !unshown.has(m.key)) : media
}

/** When a file was shared, as the conversation says it: the time today, else the day and the time. */
export function sharedWhen(iso: string, now = new Date()): string {
  const at = new Date(iso)
  const time = at.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  if (at.toDateString() === now.toDateString()) return time
  return `${at.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}, ${time}`
}
