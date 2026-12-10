import { describe, expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { collapseIntermediateSteps, conversationRows, stepsSummary, toolName, toolRunSummary } from './rows'

let seq = 0
const tool = (tool_name: string, text: string, extra: Partial<ConversationItem> = {}): ConversationItem => ({
  seq: ++seq,
  kind: 'tool',
  tool_name,
  text,
  status: 'done',
  ...extra,
})
const reply = (text: string): ConversationItem => ({ seq: ++seq, kind: 'reply', text })

describe('conversationRows', () => {
  it('folds runs of tool calls between prose, and leaves out turn ends', () => {
    const rows = conversationRows([reply('a'), tool('Bash', 'ls'), tool('Read', '/x'), reply('b'), { seq: ++seq, kind: 'result' }])
    expect(rows.map((r) => (r.kind === 'tools' ? r.items.length : r.item.text))).toEqual(['a', 2, 'b'])
  })
})

describe('the next step the agent offers', () => {
  const step = (status: ConversationItem['status']): ConversationItem => ({
    seq: ++seq, kind: 'next_step', text: 'Read it.', ask: 'Start?', status, actions: [{ label: 'Start', message: 'Go.' }],
  }) // prettier-ignore

  it('comes last, after the closing reply, while nobody has answered it', () => {
    const rows = conversationRows([step('pending'), reply('Done reading.')])
    expect(rows.map((r) => r.kind)).toEqual(['item', 'next'])
  })

  it('goes once the owner wrote', () => {
    expect(conversationRows([step('answered'), reply('a')]).map((r) => r.kind)).toEqual(['item'])
  })
})

describe('toolRunSummary', () => {
  it("tells a single call by the agent's own description", () => {
    expect(toolRunSummary([tool('Bash', 'make check', { description: 'Run all checks' })]).text).toBe('Run all checks')
  })

  it('else by what it did to what', () => {
    expect(toolRunSummary([tool('Read', '/home/u/app/src/main.tsx')]).text).toBe('Read main.tsx')
    expect(toolRunSummary([tool('Bash', 'git status\ngit log')]).text).toBe('Ran git status')
  })

  it('counts several calls by kind, in the order they ran, and failures apart', () => {
    const summary = toolRunSummary([
      tool('Bash', 'a', { status: 'error' }),
      tool('Read', '/a'),
      tool('Bash', 'b'),
      tool('Edit', '/b'),
      tool('Bash', 'c', { status: 'error' }),
      tool('Bash', 'd'),
    ])
    expect(summary).toEqual({ text: 'Ran 4 commands, read 1 file, edited 1 file', failed: 2, running: false })
  })

  it('names MCP and other tools by their own name', () => {
    expect(toolName(tool('mcp__ccd_turn__wrap_up', '{}'))).toBe('wrap up')
    expect(toolRunSummary([tool('mcp__ccd_turn__update_plan', '{}'), tool('mcp__ccd_turn__wrap_up', '{}')]).text).toBe(
      'Updated the plan, used wrap up',
    )
  })

  it('says when a call is still running', () => {
    expect(toolRunSummary([tool('Bash', 'sleep 9', { status: 'running' })]).running).toBe(true)
  })
})

describe('Codex tool runs', () => {
  it('counts Codex tools like their Claude Code kin', () => {
    const run = [tool('exec_command', 'pytest -q'), tool('exec_command', 'ls'), tool('apply_patch', 'a.py'), tool('update_plan', '…')]
    expect(toolRunSummary(run).text).toBe('Ran 2 commands, edited 1 file, updated the plan')
  })
})

describe('Multi-agent tool runs', () => {
  it('summarizes standard tool names consistently across agents', () => {
    const run = [
      tool('run_command', 'npm test'),
      tool('read_file', '/repo/a.ts'),
      tool('edit_file', '/repo/b.ts'),
      tool('grep_search', 'foo'),
    ]
    expect(toolRunSummary(run).text).toBe('Ran 1 command, read 1 file, edited 1 file, searched 1 time')
  })
})

describe('collapseIntermediateSteps', () => {
  it('collapses a multi-step turn of tool runs, progress updates, and final thinking into one single row above the final reply', () => {
    const prompt: ConversationItem = { seq: ++seq, kind: 'prompt', text: 'Ship it' }
    const rows = conversationRows([
      prompt,
      tool('Bash', 'git status'),
      reply('Checking tests.'),
      tool('Bash', 'pytest'),
      reply('Building app.'),
      tool('Read', '/repo/a.ts'),
      { ...reply('All done.'), thinking: 'Everything passed.' },
    ])
    const collapsed = collapseIntermediateSteps(rows)
    expect(collapsed.map((r) => r.kind)).toEqual(['item', 'steps', 'item'])
    const steps = collapsed[1]!
    expect(steps.kind).toBe('steps')
    if (steps.kind === 'steps') {
      expect(steps.rows).toHaveLength(6)
      expect(stepsSummary(steps.rows).text).toBe('Ran 2 commands, read 1 file, 2 updates')
      expect(steps.rows[5]).toMatchObject({ kind: 'thinking', text: 'Everything passed.' })
    }
    const finalRow = collapsed[2]!
    expect(finalRow.kind === 'item' && finalRow.hideThinking).toBe(true)
  })

  it('absorbs final reply thinking into a single preceding tool run so only one summary row sits above the answer', () => {
    const prompt: ConversationItem = { seq: ++seq, kind: 'prompt', text: 'Check tests' }
    const rows = conversationRows([prompt, tool('Bash', 'pytest'), { ...reply('Passed.'), thinking: 'Verify exit code.' }])
    const collapsed = collapseIntermediateSteps(rows)
    expect(collapsed.map((r) => r.kind)).toEqual(['item', 'tools', 'item'])
    expect(collapsed[1]).toMatchObject({ kind: 'tools', trailingThinking: 'Verify exit code.' })
    expect(collapsed[2]).toMatchObject({ kind: 'item', hideThinking: true })
  })

  it('collapses in-progress progress updates followed by tools even before the final reply arrives', () => {
    const prompt: ConversationItem = { seq: ++seq, kind: 'prompt', text: 'Inspect' }
    const rows = conversationRows([prompt, reply('Looking at files.'), tool('Read', '/repo/a.ts', { status: 'running' })])
    const collapsed = collapseIntermediateSteps(rows)
    expect(collapsed.map((r) => r.kind)).toEqual(['item', 'steps'])
    if (collapsed[1]?.kind === 'steps') {
      expect(stepsSummary(collapsed[1].rows)).toEqual({ text: 'Read a.ts, 1 update', failed: 0, running: true })
    }
  })

  it('collapses earlier replies before the final reply in a prompted turn even without tools in between', () => {
    const prompt: ConversationItem = { seq: ++seq, kind: 'prompt', text: 'Draft plan' }
    const rows = conversationRows([prompt, reply('Step 1: outline.'), { ...reply('Final answer.'), thinking: 'Polish wording.' }])
    const collapsed = collapseIntermediateSteps(rows)
    expect(collapsed.map((r) => r.kind)).toEqual(['item', 'steps', 'item'])
    if (collapsed[1]?.kind === 'steps') {
      expect(stepsSummary(collapsed[1].rows).text).toBe('1 update')
    }
    expect(collapsed[2]).toMatchObject({ kind: 'item', hideThinking: true })
  })
})
