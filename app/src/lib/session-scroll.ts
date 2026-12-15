/**
 * In-memory scroll positions for open session tabs (per browser visit, cleared when a tab is closed or
 * replaced). Returning to an open tab restores the reader's place instead of jumping back to the bottom;
 * sessions left at the bottom keep no entry so they continue following new output.
 */
export interface ConversationScrollState {
  /** Pixel `scrollTop` when the reader last scrolled up. */
  top: number
  /** Key of the topmost visible entry (`entryKey`), used to restore accurately across virtualized rows. */
  anchorKey?: string
  /** Pixel offset from the anchor entry's top edge to the scroller's top edge. */
  anchorOffset?: number
  /** Key of the newest entry seen when saving, so "New messages" shows only if newer items arrived while away. */
  lastKey?: string
}

export interface TerminalScrollState {
  /** Pixel `scrollTop` when the reader last scrolled up. */
  top: number
}

const conversationScroll = new Map<string, ConversationScrollState>()
const terminalScroll = new Map<string, TerminalScrollState>()

export const getConversationScroll = (sessionKey: string) => conversationScroll.get(sessionKey)

export function setConversationScroll(sessionKey: string, state: ConversationScrollState | null) {
  if (state === null) conversationScroll.delete(sessionKey)
  else conversationScroll.set(sessionKey, state)
}

export const getTerminalScroll = (sessionKey: string) => terminalScroll.get(sessionKey)

export function setTerminalScroll(sessionKey: string, state: TerminalScrollState | null) {
  if (state === null) terminalScroll.delete(sessionKey)
  else terminalScroll.set(sessionKey, state)
}

export function clearSessionScroll(sessionKey: string) {
  conversationScroll.delete(sessionKey)
  terminalScroll.delete(sessionKey)
}

export function clearAllSessionScroll() {
  conversationScroll.clear()
  terminalScroll.clear()
}
