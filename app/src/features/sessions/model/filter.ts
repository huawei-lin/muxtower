/** Which sessions the list shows for a query: its view, scope, chip and search text. */
import { belongingsOf } from './belongs'
import { inChip } from './chip-groups'
import { folderRows, type Facet } from './counts'
import { nestFolders } from './folders'
import { UNKNOWN_FOLDER, isAssistant, placeOf, projectGroupOf, statusOf, type SessionEntry } from './facets'
import { inTerms, searchTerms, textScore } from './match'
import { worktreeOf } from './places'
import {
  accountLabel,
  agentLabel,
  deviceLabel,
  directlyIn,
  folderLabel,
  placeIn,
  projectLabel,
  sourceLabel,
  type SessionQuery,
} from './query'

/** The list's search: the terms of `match.ts` (the palette's too), any session with the text anywhere. */
export { searchTerms } from './match'

export function filterEntries(entries: SessionEntry[], query: SessionQuery): SessionEntry[] {
  const terms = searchTerms(query.q ?? '')
  const places = belongingsOf(entries)
  const inFolder = query.folder
    ? folderHolds(
        entries.filter((e) => !isAssistant(e.session) && placeOf(e.session) === placeIn(query.view)),
        query.folder,
      )
    : null
  return entries.filter((entry) => {
    const status = statusOf(entry.session)
    if (placeOf(entry.session) !== placeIn(query.view)) return false
    // The assistant keeps its own place at the top of every view of the list (a chip, Unread, a device…), as
    // the one session the owner talks to about all the others; only a search for words is asked to match it.
    if (isAssistant(entry.session) && placeIn(query.view) === 'listed' && !(query.q ?? '').trim()) return true
    if (placeIn(query.view) === 'listed' && query.view !== 'all' && status !== query.view) return false
    if (query.device && deviceLabel(entry) !== query.device) return false
    if (inFolder && !inFolder(entry)) return false
    if (query.agent && agentLabel(entry) !== query.agent) return false
    if (query.source && sourceLabel(entry) !== query.source) return false
    if (query.account && accountLabel(entry) !== query.account) return false
    if (query.project && projectLabel(entry, places) !== query.project) return false
    if (query.chip && !inChip(entry, query.chip, places)) return false
    return inTerms(entry, terms, places) && textScore(entry, terms.text, places) > 0
  })
}

/** The sidebar's row a session is counted on: its worktree's, else its place's (`folderRows`). */
const rowOf = (entry: SessionEntry) => worktreeOf(entry.session)?.label ?? folderLabel(entry)

/** Whether a session is listed in a folder row of the sidebar: what the row counts, by the same tree of the same
 *  sessions, so its own and those of every row under it. `all`: the sessions of the view's place, whatever else the
 *  query asks. A folder with no row of its own (an older link) holds what one there would. */
function folderHolds(all: SessionEntry[], folder: string): (entry: SessionEntry) => boolean {
  const direct = directlyIn(folder)
  if (direct) return (entry) => folderLabel(entry) === direct && !projectGroupOf(entry.session)
  const held = new Map(
    [...new Set(all.map(deviceLabel))].map((device) => {
      const rows = folderRows(all.filter((e) => deviceLabel(e) === device))
      const listed = rows.some((r) => r.label === folder) ? rows : [...rows, { label: folder, count: 0, needs: 0 }]
      const under = new Set([folder])
      // Each row comes after its parent's.
      for (const { item, parent } of nestFolders<Facet>(listed, UNKNOWN_FOLDER)) if (parent && under.has(parent)) under.add(item.label)
      return [device, under]
    }),
  )
  return (entry) => Boolean(held.get(deviceLabel(entry))?.has(rowOf(entry)))
}
