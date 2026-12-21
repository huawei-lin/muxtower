import { textCells } from '@/lib/cell-width'
import type { Belongings } from './belongs'
import { folderName, folderOf, type SessionEntry } from './facets'

/** A folder's name as a row shows it: `head`, the part it shares with a sibling, which gives way first (down to
 *  an ellipsis), then `tail`, the part that tells it apart. `head` is empty when nothing is shared. */
export interface FolderSplit {
  head: string
  tail: string
}

/** Where a name may be cut: after one of these, so a cut never splits a word. */
const SEPARATOR = /[-_./\s]/
/** A shared part shorter than this is kept: dropping it would save little more than the ellipsis it costs. */
const MIN_HEAD = 3

const isSeparator = (ch: string | undefined) => ch !== undefined && SEPARATOR.test(ch)

/** How many characters (code units) two names share at their start. */
function sharedLength(a: string, b: string) {
  const n = Math.min(a.length, b.length)
  let i = 0
  while (i < n && a[i] === b[i]) i++
  return i
}

/** Where `name` may be cut against `other`: just after the last separator inside what they share. Both may
 *  also end a word right where they part ("acme-web" against "acme-web-logo": after the "-" that follows). */
function cutAgainst(name: string, other: string) {
  let shared = sharedLength(name, other)
  if (shared < name.length && isSeparator(name[shared]) && (shared === other.length || isSeparator(other[shared]))) shared++
  for (let i = shared; i > 0; i--) if (isSeparator(name[i - 1])) return i
  return 0
}

/**
 * Each sibling folder name split into the part it shares and the part that tells it apart. Siblings are the
 * folders of one project's sessions (`folderSplitsOf`). A name is cut after the longest run it shares with
 * any other sibling, at a separator ("-", "_", "/", ".", a space): never inside a word, so names that share
 * no separator-ended run (most CJK names) stay whole. A name another sibling begins with, as a whole word
 * ("acme-web" beside "acme-web-logo": the main checkout beside its worktrees), stays whole: it has no part of
 * its own to show. A name alone, or the same as every sibling, stays whole. So does a run under `MIN_HEAD`.
 */
export function distinguishingParts(names: readonly string[]): Map<string, FolderSplit> {
  const distinct = [...new Set(names)]
  const splits = new Map<string, FolderSplit>()
  for (const name of distinct) {
    const others = distinct.filter((o) => o !== name)
    const isStem = others.some((o) => o.startsWith(name) && isSeparator(o[name.length]))
    let cut = isStem ? 0 : Math.max(0, ...others.map((o) => cutAgainst(name, o)))
    while (cut > 0 && cut < name.length && isSeparator(name[cut])) cut++ // "a--b": no separator to start the tail
    if (cut < MIN_HEAD || cut >= name.length) cut = 0
    splits.set(name, { head: name.slice(0, cut), tail: name.slice(cut) })
  }
  return splits
}

/** The characters a cut folder always keeps in view (`folderLeast`): enough to tell it from its siblings. */
export const FOLDER_KEEPS = 5

/** A cell of the folder's small text, in rem: wider than its average letter (and than a "0"), so
 *  `FOLDER_KEEPS` of them show at least that many characters. */
const CELL_REM = 0.5
/** An ellipsis of it, in rem: `CutHead`'s room for one (1em of that text), more than the glyph. */
const ELLIPSIS_REM = 0.75

/**
 * The least width a folder's field keeps, in rem, for `FitLine`: its icon and gap (1rem), the head's ellipsis
 * where it has one, its first `FOLDER_KEEPS` characters and the tail's own ellipsis when there are more. A
 * character is counted as its cells (`textCells`: a CJK one is two). In rem, never `ch` or `em`: the last
 * field's cap takes it off in that field's own font, which is larger (the role's), and would let the role give
 * way before the folder is at its least. A name no longer than that keeps its whole width: it is never cut.
 */
export function folderLeast({ head, tail }: FolderSplit): number {
  const chars = Array.from(tail)
  const kept = chars.slice(0, FOLDER_KEEPS).join('')
  const ellipses = (head ? 1 : 0) + (chars.length > FOLDER_KEEPS ? 1 : 0)
  return 1 + ellipses * ELLIPSIS_REM + textCells(kept) * CELL_REM
}

/** The split of a whole name: nothing shared (a folder with no siblings). */
export const wholeName = (name: string): FolderSplit => ({ head: '', tail: name })

/** Each session's folder name split against its siblings': the folders of every known session in the same
 *  project (`places`, among every known session, as the list's groups), so a row reads the same whatever the
 *  list's grouping, filter or search. A session in Other has no siblings. One lookup per list. */
export function folderSplitsOf(entries: SessionEntry[], places: Belongings): (entry: SessionEntry) => FolderSplit | null {
  let byPlaces = cache.get(entries)
  if (!byPlaces) cache.set(entries, (byPlaces = new WeakMap()))
  let found = byPlaces.get(places)
  if (!found) {
    const byProject = new Map<string, string[]>()
    for (const entry of entries) {
      const place = places(entry)
      const folder = folderOf(entry.session)
      if (place.kind === 'other' || !folder) continue
      const key = `${place.kind}:${place.name}`
      byProject.set(key, [...(byProject.get(key) ?? []), folderName(folder)])
    }
    const splits = new Map([...byProject].map(([key, names]) => [key, distinguishingParts(names)]))
    found = (entry) => {
      const folder = folderOf(entry.session)
      if (!folder) return null
      const name = folderName(folder)
      const place = places(entry)
      return splits.get(`${place.kind}:${place.name}`)?.get(name) ?? wholeName(name)
    }
    byPlaces.set(places, found)
  }
  return found
}
/** By the list and by where its sessions belong: the lookup depends on both. */
const cache = new WeakMap<SessionEntry[], WeakMap<Belongings, (entry: SessionEntry) => FolderSplit | null>>()
