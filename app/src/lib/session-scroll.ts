/**
 * In-memory scroll and disclosure positions for open session tabs (per browser visit, cleared when a tab is
 * closed or replaced). Returning to an open tab restores the reader's exact place instead of jumping back to
 * the bottom; sessions left at the bottom keep no entry so they continue following new output.
 */
export interface ConversationScrollState {
  /** Pixel `scrollTop` when the reader last scrolled up. */
  top: number
  /** Key of the topmost visible entry (`entryKey`), used to restore accurately across virtualized rows. */
  anchorKey?: string
  /** Signed pixel offset (`scrollerTop - rowTop`) from the anchor entry's top edge to the scroller's top edge. */
  anchorOffset?: number
  /** Key of the newest entry seen when saving, so "New messages" shows only if newer items arrived while away. */
  lastKey?: string
}

export interface TerminalScrollState {
  /** Pixel `scrollTop` when the reader last scrolled up. */
  top: number
  /** Distance from the bottom (`scrollHeight - clientHeight - scrollTop`), stable across scrollback depth changes. */
  fromBottom: number
}

const conversationScroll = new Map<string, ConversationScrollState>()
const conversationOpened = new Map<string, Set<string>>()
const terminalScroll = new Map<string, TerminalScrollState>()

export const getConversationScroll = (sessionKey: string) => conversationScroll.get(sessionKey)

export function setConversationScroll(sessionKey: string, state: ConversationScrollState | null) {
  if (state === null) conversationScroll.delete(sessionKey)
  else conversationScroll.set(sessionKey, state)
}

export const getConversationOpened = (sessionKey: string): Set<string> | undefined => conversationOpened.get(sessionKey)

export function setConversationOpened(sessionKey: string, opened: ReadonlySet<string>) {
  if (!opened.size) conversationOpened.delete(sessionKey)
  else conversationOpened.set(sessionKey, new Set(opened))
}

export const getTerminalScroll = (sessionKey: string) => terminalScroll.get(sessionKey)

export function setTerminalScroll(sessionKey: string, state: TerminalScrollState | null) {
  if (state === null) terminalScroll.delete(sessionKey)
  else terminalScroll.set(sessionKey, state)
}

export function clearSessionScroll(sessionKey: string) {
  conversationScroll.delete(sessionKey)
  conversationOpened.delete(sessionKey)
  terminalScroll.delete(sessionKey)
}

export function clearAllSessionScroll() {
  conversationScroll.clear()
  conversationOpened.clear()
  terminalScroll.clear()
}
