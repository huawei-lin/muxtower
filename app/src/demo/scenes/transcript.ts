import type { ConversationItem, MediaRef } from '@/lib/api/types'
import { type Muxtower, type Sender, ago, muxtowerPrompt, prompt, reply, teamTask, tool } from './session'
import { type Line, answered, codexAnswered, codexDid, codexSaid, ran, said } from './terminal'

type ToolTurn = {
  tool: 'Read' | 'Edit' | 'Write' | 'Bash' | 'Grep' | 'mcp__muxtower__send_task'
  on: string
  description?: string
  result: string[]
}
/** One part of a session's earlier work: the owner's message (or a teammate's task, `from`), the agent's
 *  answer, or a tool it ran (what it ran on, a line saying what it is for, and what it printed). */
export type Turn = ({ you: string; minutesAgo?: number; from?: Sender | Muxtower } | { says: string } | ToolTurn) & { media?: MediaRef[] }

export const you = (text: string, minutesAgo?: number): Turn => ({ you: text, minutesAgo })
/** A teammate's task, as it arrives: headed with who sent it. */
export const task = (from: Sender, text: string, minutesAgo?: number): Turn => ({ you: text, minutesAgo, from })
/** An event of a session it watches, typed in by muxtower (`watch_session`): its number, and the line. */
export const watched = (event: number, text: string, minutesAgo?: number): Turn => ({ you: text, minutesAgo, from: { event } })
/** A trigger's delivery, as it arrives: its data, headed with the trigger's name. */
export const triggered = (trigger: string, text: string, minutesAgo?: number): Turn => ({ you: text, minutesAgo, from: { trigger } })
/** The agent handing work or a report to a teammate (`send_task`). */
export const sendTask = (to: string, text: string): Turn => ({
  tool: 'mcp__muxtower__send_task',
  on: `${to}: ${text}`,
  description: `Send a task to ${to}`,
  result: ['delivered'],
})
export const says = (text: string): Turn => ({ says: text })
export const read = (path: string, lines: number): Turn => ({ tool: 'Read', on: path, result: [`Read ${lines} lines`] })
export const grep = (pattern: string, files: number): Turn => ({
  tool: 'Grep',
  on: pattern,
  result: [`Found ${files} file${files === 1 ? '' : 's'}`],
})
export const edit = (path: string, added: number, removed = 0): Turn => ({
  tool: 'Edit',
  on: path,
  result: [
    `Updated ${path} with ${added} addition${added === 1 ? '' : 's'}${removed ? ` and ${removed} removal${removed === 1 ? '' : 's'}` : ''}`,
  ],
})
export const write = (path: string, lines: number): Turn => ({ tool: 'Write', on: path, result: [`Wrote ${lines} lines to ${path}`] })
export const bash = (command: string, description: string, ...result: string[]): Turn => ({
  tool: 'Bash',
  on: command,
  description,
  result,
})

/** A turn that shows pictures or videos under it (`ConversationItem.media`): files it names, or (a tool's)
 *  images in its result. The demo serves them by name (`demo/media.ts`). */
export const showing = (turn: Turn, ...media: MediaRef[]): Turn => ({ ...turn, media })

/** What Claude Code calls each tool on its screen. */
const CLAUDE_TITLE: Record<string, string> = { Edit: 'Update', Grep: 'Search', mcp__muxtower__send_task: 'muxtower - send_task (MCP)' }

function codexLines(turn: ToolTurn): Line[] {
  if (turn.tool === 'Bash') return codexDid(`Ran ${turn.on}`, ...turn.result)
  if (turn.tool === 'Read' || turn.tool === 'Grep') return codexDid('Explored', `${turn.tool === 'Read' ? 'Read' : 'Search'} ${turn.on}`)
  return codexDid(turn.result[0] ?? `Edited ${turn.on}`)
}

/** How each agent's terminal draws a turn. */
const SCREENS = {
  claude: { said, answered, ran: (turn: ToolTurn) => ran(`${CLAUDE_TITLE[turn.tool] ?? turn.tool}(${turn.on})`, ...turn.result) },
  codex: { said: codexSaid, answered: codexAnswered, ran: codexLines },
}

/** The screen lines and conversation items of `turns`, numbered from `seq`; `next` is the seq after them. */
export function transcript(agent: keyof typeof SCREENS, turns: Turn[], seq = 1) {
  const draws = SCREENS[agent]
  const history: Line[] = []
  const items: ConversationItem[] = []
  // A reply, and the tools before it, come a moment after the prompt they answer (as a real one is stamped).
  let asked: number | undefined
  const after = (seconds: number) => (asked === undefined ? null : ago(Math.max(0, asked - seconds / 60)))
  for (const turn of turns) {
    const n = seq + items.length
    if ('you' in turn) {
      asked = turn.minutesAgo
      const at = turn.minutesAgo === undefined ? null : ago(turn.minutesAgo)
      const from = turn.from
      const item = !from
        ? prompt(n, { text: turn.you, at })
        : 'event' in from || 'trigger' in from
          ? muxtowerPrompt(n, from, { text: turn.you, at })
          : teamTask(n, from, { text: turn.you, at })
      history.push(...draws.said(item.text ?? ''))
      items.push(item)
    } else if ('says' in turn) {
      history.push(...draws.answered(turn.says))
      items.push(reply(n, { text: turn.says, at: after(40), media: turn.media ?? [] }))
    } else {
      history.push(...draws.ran(turn))
      items.push(
        tool(n, {
          tool_name: turn.tool,
          text: turn.on,
          description: turn.description ?? null,
          status: 'done',
          at: after(10),
          media: turn.media ?? [],
        }),
      )
    }
  }
  return { history, items, next: seq + items.length }
}
