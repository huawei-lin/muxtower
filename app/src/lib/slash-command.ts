/** A message that is the agent's own command (`/compact`, `/model opus`): one word after the slash, never a path. */
export const isSlashCommand = (text: string) => /^\/[^\s/]+(\s|$)/.test(text.trim())
