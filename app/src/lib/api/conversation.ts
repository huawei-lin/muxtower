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

/** Which of the agent's conversations each one shown is of (`Conversation.thread`), by `daemonId/sessionId`: set as
 *  it is read over HTTP. */
export const threads = new Map<string, string | null>()

/** Which run of numbers the seqs of each one shown are of (`Conversation.numbering`), by `daemonId/sessionId`. */
export const numberings = new Map<string, string | null>()

/** Whether a stream frame is from a conversation the agent started again (Claude Code's /clear: a new transcript,
 *  whose items have seqs of their own, from its start). By its `thread`, when the frame and the one shown name one;
 *  else (a daemon that names none, a source without threads) by an item not shown, older than the newest shown:
 *  within one conversation a new item is always newer. Not merged: the conversation is read again. */
export function startedOver(
  shown: ConversationItem[] | undefined,
  incoming: ConversationItem[],
  thread?: string | null,
  shownThread?: string | null,
): boolean {
  if (thread != null && shownThread != null) return thread !== shownThread
  const newest = shown?.at(-1)?.seq
  if (newest === undefined) return false
  const seqs = new Set(shown!.map((item) => item.seq))
  return incoming.some((item) => item.seq < newest && !seqs.has(item.seq))
}

/** Whether a conversation read is of another one than was read before (`Conversation.thread`): shown in place of
 *  all, never with what was shown (`caughtUp`), as seqs of two conversations say nothing of their order. */
export const otherThread = (before: string | null | undefined, now: string | null | undefined) =>
  before != null && now != null && before !== now
