import type { ConversationItem } from './types'

/** The newest items a conversation keeps here, as the daemon does: a session left open for hours does not
 *  grow without end (each one rendered, and kept, for as long as the tab is open). */
export const MAX_ITEMS = 400

/** Conversation items are keyed by `seq`; a changed item (a tool finishing, a prompt answered) arrives
 *  again with the same seq and replaces the old one. A stream frame carries only items that are new or
 *  changed, so each replaces what it has without being compared (items have no revision to compare by).
 *  Only the newest `MAX_ITEMS` are kept. */
export function mergeItems(shown: ConversationItem[] | undefined, incoming: ConversationItem[]): ConversationItem[] {
  const bySeq = new Map((shown ?? []).map((item) => [item.seq, item]))
  for (const item of incoming) bySeq.set(item.seq, item)
  const merged = [...bySeq.values()].sort((a, b) => a.seq - b.seq)
  return merged.length > MAX_ITEMS ? merged.slice(-MAX_ITEMS) : merged
}

/** The latest items, read again over HTTP (on opening, after a reconnect, or when the stream fell behind),
 *  in place of what is shown: what is shown from before them may lie across a gap that was never received
 *  (a daemon restart, a stream that stopped carrying it), and must not be shown as if nothing happened
 *  there. Kept: what the stream brought newer than them meanwhile. Not compared item by item: an item can
 *  change in place with nothing to tell it by but all its fields, and a re-read is rare (its drawn rows are
 *  drawn again once; a reply's Markdown is kept by its text). */
export function caughtUp(shown: ConversationItem[] | undefined, latest: ConversationItem[]): ConversationItem[] {
  if (!shown?.length) return latest
  if (!latest.length) return shown
  const end = latest.at(-1)!.seq
  return latest.concat(shown.filter((item) => item.seq > end))
}
