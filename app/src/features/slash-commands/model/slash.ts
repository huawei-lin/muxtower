import type { SlashCommand } from '@/lib/api/types'

/** A command is offered once the owner sent it this many times (the hub lists only those; checked here too). */
export const MIN_USES = 2
/** At most this many are offered at once. */
export const MAX_SHOWN = 6

/** The command being typed: the whole box is `/` and a word (or the `/` alone), the caret inside it. The menu
 *  then offers commands starting with what follows the slash; anything else in the box, and it is a message. */
export function slashAt(value: string, caret: number): { start: number; query: string } | null {
  if (caret < 1 || !/^\/[^\s/]*$/.test(value)) return null
  return { start: 0, query: value.slice(1) }
}

const newer = (a: SlashCommand, b: SlashCommand) => Date.parse(b.last_used) - Date.parse(a.last_used)

/** What to offer for `query` (what follows the slash): commands used at least `MIN_USES` times whose word
 *  starts with it (any case), the most used first, then the latest used; at most `MAX_SHOWN`. */
export function suggestedCommands(commands: readonly SlashCommand[], query: string): SlashCommand[] {
  const typed = query.toLowerCase()
  return commands
    .filter((c) => c.uses >= MIN_USES && c.command.toLowerCase().startsWith(typed))
    .sort((a, b) => b.uses - a.uses || newer(a, b))
    .slice(0, MAX_SHOWN)
}
