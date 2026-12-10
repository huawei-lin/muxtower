import type { ConversationItem } from '@/lib/api/types'

/** A row produced directly by `conversationRows`: an item, a tool run, or a pending next step. */
export type BaseRow =
  { kind: 'item'; item: ConversationItem } | { kind: 'tools'; items: ConversationItem[] } | { kind: 'next'; item: ConversationItem }

/** One step inside a collapsed `steps` group: a tool run, an intermediate update, or absorbed thinking. */
export type StepRow = BaseRow | { kind: 'thinking'; seq: number; text: string }

/** What the conversation shows: `BaseRow`s (optionally carrying a final reply's absorbed thought on a
 *  preceding tool run, or hiding an absorbed thought on the final reply) plus multi-step intermediate
 *  work collapsed into one quiet summary row (`collapseIntermediateSteps`). */
export type Row =
  | { kind: 'item'; item: ConversationItem; hideThinking?: boolean }
  | { kind: 'tools'; items: ConversationItem[]; trailingThinking?: string }
  | { kind: 'next'; item: ConversationItem }
  | { kind: 'steps'; rows: StepRow[] }

export function conversationRows(items: ConversationItem[]): BaseRow[] {
  const out: BaseRow[] = []
  let next: ConversationItem | undefined
  for (const item of items) {
    const last = out[out.length - 1]
    if (item.kind === 'next_step') next = item
    else if (item.kind === 'tool' && last?.kind === 'tools') last.items.push(item)
    else if (item.kind === 'tool') out.push({ kind: 'tools', items: [item] })
    else if (item.kind !== 'result') out.push({ kind: 'item', item })
  }
  if (next?.status === 'pending' && next.actions?.length) out.push({ kind: 'next', item: next })
  return out
}

/** A tool's name for people: MCP tools (`mcp__<server>__<tool>`) by their own name. */
export const toolName = (tool: ConversationItem) => (tool.tool_name ?? 'tool').replace(/^mcp__.+?__/, '').replaceAll('_', ' ')

const firstLine = (text: string | null | undefined, max = 60) => {
  const line = (text ?? '').split('\n')[0].trim()
  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}
const baseName = (path: string | null | undefined) => (path ?? '').split('/').filter(Boolean).pop() ?? ''

/** What a kind of tool call does, as a verb phrase for one call (with its target) and for several. */
interface Activity {
  one: (tool: ConversationItem) => string
  many: (n: number) => string
}
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
const ACTIVITIES: Record<string, Activity> = {
  command: { one: (t) => `Ran ${firstLine(t.text)}`, many: (n) => `ran ${plural(n, 'command')}` },
  read: { one: (t) => `Read ${baseName(t.text)}`, many: (n) => `read ${plural(n, 'file')}` },
  edit: { one: (t) => `Edited ${baseName(t.text)}`, many: (n) => `edited ${plural(n, 'file')}` },
  search: { one: (t) => `Searched for ${firstLine(t.text, 40)}`, many: (n) => `searched ${plural(n, 'time')}` },
  web: { one: (t) => `Searched the web for ${firstLine(t.text, 40)}`, many: (n) => `searched the web ${plural(n, 'time')}` },
  fetch: { one: (t) => `Fetched ${firstLine(t.text, 50)}`, many: (n) => `fetched ${plural(n, 'page')}` },
  agent: { one: (t) => `Ran an agent: ${firstLine(t.text, 50)}`, many: (n) => `ran ${plural(n, 'agent')}` },
  plan: { one: () => 'Updated the plan', many: () => 'updated the plan' },
}
const KIND_OF: Record<string, keyof typeof ACTIVITIES> = {
  Bash: 'command',
  PowerShell: 'command',
  BashOutput: 'command',
  Read: 'read',
  NotebookRead: 'read',
  Edit: 'edit',
  MultiEdit: 'edit',
  Write: 'edit',
  NotebookEdit: 'edit',
  Grep: 'search',
  Glob: 'search',
  LS: 'search',
  WebSearch: 'web',
  WebFetch: 'fetch',
  Task: 'agent',
  Agent: 'agent',
  TodoWrite: 'plan',
  // Codex
  exec_command: 'command',
  shell: 'command',
  local_shell: 'command',
  write_stdin: 'command',
  apply_patch: 'edit',
  view_image: 'read',
  web_search: 'web',
  update_plan: 'plan',
  spawn_agent: 'agent',
  // Standard / multi-agent tools
  run_command: 'command',
  read_file: 'read',
  view_file: 'read',
  edit_file: 'edit',
  write_file: 'edit',
  replace_file_content: 'edit',
  multi_replace_file_content: 'edit',
  grep_search: 'search',
  find_by_name: 'search',
  list_dir: 'search',
  search_web: 'web',
  read_url_content: 'fetch',
  invoke_subagent: 'agent',
}
const activityOf = (tool: ConversationItem): Activity => {
  const kind = KIND_OF[tool.tool_name ?? ''] ?? (/plan/i.test(tool.tool_name ?? '') ? 'plan' : undefined)
  if (kind) return ACTIVITIES[kind]
  const name = toolName(tool)
  return { one: () => `Used ${name}`, many: (n) => (n === 1 ? `used ${name}` : `used ${name} ${n} times`) }
}

/** One line for a run of tool calls, like "Ran 4 commands, read 2 files": a single call is told by its
 *  own description when the agent gave one, else by what it did to what. Failures are counted apart. */
export function toolRunSummary(tools: ConversationItem[]): { text: string; failed: number; running: boolean } {
  const failed = tools.filter((t) => t.status === 'error').length
  const running = tools.some((t) => t.status === 'running')
  if (tools.length === 1) {
    const [tool] = tools
    return { text: tool.description ?? activityOf(tool).one(tool), failed, running }
  }
  const counts = new Map<string, { activity: Activity; n: number }>()
  for (const tool of tools) {
    const activity = activityOf(tool)
    const key = activity.many(2) // one entry per activity, in the order they first ran
    const entry = counts.get(key) ?? { activity, n: 0 }
    entry.n += 1
    counts.set(key, entry)
  }
  const text = [...counts.values()].map(({ activity, n }) => activity.many(n)).join(', ')
  return { text: text.charAt(0).toUpperCase() + text.slice(1), failed, running }
}

/** One-line preview of an intermediate progress reply when folded after the final reply arrives. */
export const replyPreview = (text: string | null | undefined, max = 72) => firstLine(text, max) || 'Intermediate update'

/** Indexes in `rows` of mid-turn progress replies: any reply followed by a tool run in the same turn,
 *  or any earlier reply before the turn's final reply when the turn started with a prompt or ran tools. */
export function intermediateReplies(rows: Row[]): Set<number> {
  const out = new Set<number>()
  let turnStart = 0
  const markTurn = (end: number) => {
    const prompted = turnStart > 0
    let lastReply = -1
    let lastTool = -1
    for (let i = end - 1; i >= turnStart; i--) {
      const row = rows[i]!
      if (lastReply < 0 && row.kind === 'item' && row.item.kind === 'reply') lastReply = i
      if (lastTool < 0 && (row.kind === 'tools' || row.kind === 'steps')) lastTool = i
      if (lastReply >= 0 && lastTool >= 0) break
    }
    const cutoff = prompted || lastTool >= turnStart ? Math.max(lastReply, lastTool) : -1
    for (let i = turnStart; i < cutoff; i++) {
      const row = rows[i]!
      if (row.kind === 'item' && row.item.kind === 'reply') out.add(i)
    }
  }
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i]!
    if (row.kind === 'item' && row.item.kind === 'prompt') {
      markTurn(i)
      turnStart = i + 1
    }
  }
  markTurn(rows.length)
  return out
}

/** Collapses contiguous runs of intermediate work (tool runs, mid-turn progress updates, and the final
 *  reply's own thinking when preceded by work) into one quiet summary row so turns stay collapsed by
 *  default both while working and once the final answer arrives. */
export function collapseIntermediateSteps(rows: BaseRow[]): Row[] {
  const intermediate = intermediateReplies(rows)
  const out: Row[] = []
  let turnStart = 0

  const flushTurn = (end: number) => {
    let lastReply = -1
    let lastTool = -1
    for (let i = end - 1; i >= turnStart; i--) {
      const row = rows[i]!
      if (lastReply < 0 && row.kind === 'item' && row.item.kind === 'reply') lastReply = i
      if (lastTool < 0 && row.kind === 'tools') lastTool = i
      if (lastReply >= 0 && lastTool >= 0) break
    }
    const finalReply = lastReply >= turnStart && lastReply > lastTool ? lastReply : -1
    const limit = finalReply >= 0 ? finalReply : end

    let i = turnStart
    while (i < limit) {
      const row = rows[i]!
      const isStep = row.kind === 'tools' || intermediate.has(i)
      if (!isStep) {
        out.push(row)
        i++
        continue
      }
      let j = i
      while (j < limit && (rows[j]!.kind === 'tools' || intermediate.has(j))) j++
      if (j - i >= 2) out.push({ kind: 'steps', rows: rows.slice(i, j) })
      else for (let k = i; k < j; k++) out.push(rows[k]!)
      i = j
    }

    if (finalReply >= 0) {
      const replyRow = rows[finalReply]!
      const replyThinking = replyRow.kind === 'item' ? replyRow.item.thinking : undefined
      const prev = out[out.length - 1]
      const prevIsWork =
        limit > turnStart &&
        prev !== undefined &&
        (prev.kind === 'steps' ||
          prev.kind === 'tools' ||
          (prev.kind === 'item' && prev.item.kind === 'reply' && intermediate.has(finalReply - 1)))
      if (replyThinking && prevIsWork && replyRow.kind === 'item') {
        const thought: StepRow = { kind: 'thinking', seq: replyRow.item.seq, text: replyThinking }
        if (prev.kind === 'steps') {
          prev.rows.push(thought)
        } else if (prev.kind === 'tools') {
          out[out.length - 1] = { ...prev, trailingThinking: replyThinking }
        } else if (prev.kind === 'item') {
          out[out.length - 1] = { kind: 'steps', rows: [prev, thought] }
        }
        out.push({ kind: 'item', item: replyRow.item, hideThinking: true })
      } else {
        out.push(replyRow)
      }
      for (let k = finalReply + 1; k < end; k++) out.push(rows[k]!)
    }
  }

  for (let i = 0; i < rows.length; i++) {
    const row = rows[i]!
    if (row.kind === 'item' && row.item.kind === 'prompt') {
      flushTurn(i)
      out.push(row)
      turnStart = i + 1
    }
  }
  flushTurn(rows.length)
  return out
}

/** One-line summary for a collapsed group of intermediate tool runs, progress updates, and reasoning. */
export function stepsSummary(rows: StepRow[]): { text: string; failed: number; running: boolean } {
  const tools = rows.flatMap((r) => (r.kind === 'tools' ? r.items : []))
  const updates = rows.filter((r) => r.kind === 'item' && r.item.kind === 'reply').length
  if (!tools.length) {
    if (updates) return { text: `${updates} ${updates === 1 ? 'update' : 'updates'}`, failed: 0, running: false }
    return { text: 'Thought', failed: 0, running: false }
  }
  const summary = toolRunSummary(tools)
  const suffix = updates ? `, ${updates} ${updates === 1 ? 'update' : 'updates'}` : ''
  return { ...summary, text: `${summary.text}${suffix}` }
}
