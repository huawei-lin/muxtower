import type { ConversationItem } from './types'

/** The newest items a conversation keeps here, as the daemon does: a session left open for hours does not
 *  grow without end (each one rendered, and kept, for as long as the tab is open). */
export const MAX_ITEMS = 400

/** Conversation items are keyed by `seq`; a changed item (a tool finishing, a prompt answered) arrives
 *  again with the same seq and replaces the old one. Items that did not change stay the same objects (so a
 *  row of one is not drawn again). Only the newest `MAX_ITEMS` are kept. */
export function mergeItems(shown: ConversationItem[] | undefined, incoming: ConversationItem[]): ConversationItem[] {
  const bySeq = new Map((shown ?? []).map((item) => [item.seq, item]))
  for (const item of incoming) {
    const had = bySeq.get(item.seq)
    // Read again unchanged (a catch-up overlaps what is shown): the object shown stays, so is its row.
    if (!had || JSON.stringify(had) !== JSON.stringify(item)) bySeq.set(item.seq, item)
  }
  const merged = [...bySeq.values()].sort((a, b) => a.seq - b.seq)
  return merged.length > MAX_ITEMS ? merged.slice(-MAX_ITEMS) : merged
}

/** The latest items, read again over HTTP (on opening, after a reconnect, or when the stream fell behind),
 *  in place of what is shown: what is shown from before them may lie across a gap that was never received
 *  (a daemon restart, a stream that stopped carrying it), and must not be shown as if nothing happened
 *  there. Kept: what the stream brought newer than them meanwhile, and each item's object where it did not
 *  change (so its row is not drawn again). */
export function caughtUp(shown: ConversationItem[] | undefined, latest: ConversationItem[]): ConversationItem[] {
  if (!shown?.length) return latest
  if (!latest.length) return shown
  const end = latest.at(-1)!.seq
  const newer = shown.filter((item) => item.seq > end)
  return mergeItems(
    shown.filter((item) => item.seq >= latest[0]!.seq && item.seq <= end),
    latest,
  ).concat(newer)
}
