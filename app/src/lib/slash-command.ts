/** A message that is the agent's own command (`/compact`, `/model opus`): one word after the slash, never a path. Only
 *  the start counts, after whitespace and invisible format characters (a byte-order mark, a zero-width space), as the
 *  daemon reads it (`slash/syntax.py`). */
export const isSlashCommand = (text: string) => /^\/[^\s/]+(\s|$)/.test(text.replace(/^[\s\p{Cf}]+/u, ''))
