import type { ConversationItem, MediaRef, SharedFile } from '@/lib/api/types'
import { mediaKind, type MediaKind } from '@/lib/media'
import type { Row } from './rows'

/** One thing the conversation's gallery shows large, a picture or a video: a file an item names
 *  (`ConversationItem.media`, `from: 'file'`, by its path as written), an image inside a tool's result
 *  (`from: 'inline'`, by its item and place), one an agent shared (`ConversationItem.shared`), or, from a
 *  daemon too old to list `media`, an image by its absolute path (`ConversationItem.images`, `from: 'path'`).
 *  `key` is what a thumbnail opens it by. */
export type GalleryMedia = { key: string; kind: MediaKind; name: string; description?: string } & (
  | { from: 'path'; path: string }
  | { from: 'file'; path: string }
  | { from: 'inline'; seq: number; index: number; inlineId?: string }
  | { from: 'shared'; file: SharedFile }
)

const baseName = (path: string) => path.split('/').pop() ?? path

function normMediaPath(path: string): string {
  let p = path.trim()
  if (p.slice(0, 8).toLowerCase() === 'file:///') p = p.slice(7)
  while (p.startsWith('./')) p = p.slice(2)
  return p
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
      key: `inline:${seq}:${ref.index}${ref.inline_id == null ? '' : ':' + ref.inline_id}`,
      inlineId: ref.inline_id ?? undefined,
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

/** Compare only within a row and its following reply. Keep the original spelling for authorization.
 *  Removing ./ must never turn a relative path into an absolute or home-relative one. */
function rowKey(media: GalleryMedia): string {
  if (media.from !== 'file' || !media.path.startsWith('./')) return media.key
  let at = 2
  while (media.path.startsWith('./', at)) at += 2
  const rest = media.path.slice(at)
  return !rest || rest.startsWith('/') || rest.startsWith('~/') ? media.key : `file:${rest}`
}

/** A tool run leaves repeated files to its immediately following reply. Inline results are snapshots,
 *  independent of the file's current contents, even if the call names that file. */
export function rowMedia(items: ConversationItem[], followingReply?: ConversationItem): GalleryMedia[] {
  if (!followingReply && items.length === 1) {
    const item = items[0]!
    if (!item.media?.length && !item.images?.length) return []
  }
  const seen = new Set(followingReply ? itemMedia(followingReply).map(rowKey) : [])
  const out: GalleryMedia[] = []
  for (const item of items) {
    for (const media of itemMedia(item)) {
      const key = rowKey(media)
      if (seen.has(key)) continue
      seen.add(key)
      out.push(media)
    }
  }
  return out
}

export function nextReply(next?: Row): ConversationItem | undefined {
  return next?.kind === 'item' && next.item.kind === 'reply' ? next.item : undefined
}

/** The same thumbnails in row order, including folded groups, each key once. */
export function conversationMedia(rows: Row[], now = Date.now()): GalleryMedia[] {
  const out = new Map<string, GalleryMedia>()
  function collect(group: Row[]) {
    group.forEach((row, i) => {
      if (row.kind === 'team') return collect(row.group.rows)
      if (row.kind === 'next') return
      if (row.kind === 'item' && row.item.kind === 'shared') {
        const file = row.item.shared
        const media = file && !isExpired(file, now) && sharedMedia(file)
        if (media) out.set(media.key, media)
        return
      }
      const list = row.kind === 'tools' ? rowMedia(row.items, nextReply(group[i + 1])) : rowMedia([row.item])
      for (const media of list) if (!out.has(media.key)) out.set(media.key, media)
    })
  }
  collect(rows)
  return [...out.values()]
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
