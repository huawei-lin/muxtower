import { useMemo } from 'react'
import { ink } from '@/components/ui/intents'
import type { TokenRow, TokenSource } from '@/components/ui/token-menu'
import { useForgetSlashCommand, useSlashCommands } from '../api/use-slash-commands'
import { slashAt, suggestedCommands } from '../model/slash'

/**
 * What `/` offers at the start of an empty message box, for a session of `runtime`: the slash commands the
 * owner sent to that runtime's sessions at least twice (kept on the hub, learned from use), the most used
 * first, filtered by what is typed. A pick puts its last full text in the box and sends nothing (some, like
 * /clear, cannot be undone); its × forgets it. Nothing shows while none qualifies. For `InputBar`'s
 * `commands` slot.
 */
export function useSlashSource(runtime: string | undefined) {
  const { commands, refresh } = useSlashCommands(runtime)
  const forget = useForgetSlashCommand(runtime)
  return useMemo<TokenSource | undefined>(() => {
    if (!runtime) return undefined
    const rows = (query: string): TokenRow[] =>
      suggestedCommands(commands, query).map((c) => ({
        key: c.command,
        text: c.text,
        label: (
          <>
            <span className={`${ink.code} min-w-0 truncate`}>{c.text}</span>
            <span className={`${ink.meta} ml-auto shrink-0`}>{c.uses}×</span>
          </>
        ),
        remove: { label: `Forget /${c.command}`, run: () => forget.mutate(c.command) },
      }))
    return {
      label: 'Slash commands used before',
      at: (value, caret) => {
        const found = slashAt(value, caret)
        if (found && value === '/') refresh() // just opened: what another device sent shows too
        return found && rows(found.query).length ? found : null
      },
      rows,
    }
    // `forget.mutate` and `refresh` read the latest state: the source changes with the list alone.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runtime, commands])
}
