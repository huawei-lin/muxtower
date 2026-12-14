import { rowHelp, rowKey, rowLabel, type PageCategory } from './page-model'

/** Something on the settings pages a search finds: a row (`key`), or a panel's (`panel`) words. */
export interface SearchEntry {
  /** What the landing is on: a row's key, or a panel's id. */
  target: { kind: 'row'; key: string } | { kind: 'panel'; id: string; page: boolean }
  label: string
  help: string
  /** Where it is, as said beside it: "Category › Group". */
  where: string
  category: string
  /** The group a drawn panel's landing rings. */
  group: string
  /** A panel's search words (rows have none). */
  words: string
}

/** A panel as a search finds it (the registry's title and words). */
export interface SearchablePanel {
  id: string
  title: string
  words: string
  page?: boolean
}

/** Every row and panel of the page, where it is. */
export function searchIndex(categories: PageCategory[], panels: (id: string) => SearchablePanel | undefined): SearchEntry[] {
  return categories.flatMap((c) =>
    c.groups.flatMap((g) => {
      const where = `${c.title} › ${g.title}`
      const rows = [...g.rows, ...g.more].map((r): SearchEntry => ({
        target: { kind: 'row', key: rowKey(r) },
        label: rowLabel(r),
        help: rowHelp(r),
        where,
        category: c.id,
        group: g.id,
        words: '',
      }))
      const found = g.panels.map(panels).filter((p) => p !== undefined)
      const blocks = found.map((p): SearchEntry => ({
        target: { kind: 'panel', id: p.id, page: Boolean(p.page) },
        label: p.title,
        help: '',
        where,
        category: c.id,
        group: g.id,
        words: p.words,
      }))
      return [...rows, ...blocks]
    }),
  )
}

const fold = (text: string) => text.toLowerCase()

/**
 * What a search finds, best first: every word of `query` somewhere in an entry's label, help, group or words;
 * those whose label holds them all first, then the help, then the rest (the page's order within each).
 */
export function search(entries: SearchEntry[], query: string, max = 20): SearchEntry[] {
  const words = fold(query).split(/\s+/).filter(Boolean)
  if (!words.length) return []
  const rank = (e: SearchEntry) => {
    const label = fold(e.label)
    const help = fold(e.help)
    const all = `${label} ${help} ${fold(e.where)} ${fold(e.words)}`
    if (!words.every((w) => all.includes(w))) return null
    if (words.every((w) => label.includes(w))) return 0
    if (words.every((w) => label.includes(w) || help.includes(w))) return 1
    return 2
  }
  return entries
    .map((e, i) => ({ e, i, r: rank(e) }))
    .filter((x): x is { e: SearchEntry; i: number; r: number } => x.r !== null)
    .sort((a, b) => a.r - b.r || a.i - b.i)
    .slice(0, max)
    .map((x) => x.e)
}
