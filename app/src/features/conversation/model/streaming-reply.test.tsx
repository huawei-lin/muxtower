import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { ConversationView } from '../components/conversation-view'
import { extractStreamingReply, stripAnsi } from './streaming-reply'

const reply = (seq: number, text: string): ConversationItem => ({ seq, kind: 'reply', text })
const prompt = (seq: number, text: string): ConversationItem => ({ seq, kind: 'prompt', text })

describe('extractStreamingReply', () => {
  it('extracts a Codex 0.179 streaming reply with ANSI styling and CJK/curly quotes', () => {
    const ansi = [
      '› 我们来讨论 v5',
      '',
      '• Ran git status',
      '  └ M train.py',
      '',
      '\x1b[1m• 广义上可以\x1b[0m，但“严格来说”需要分开讨论：',
      '  1. Encoder 表征需要区分动态信息',
      '  2. Predictor 时距权重待验证',
      '',
      '────────────────────────────────────────────────────────────',
      '› Ask Codex to do anything',
      '────────────────────────────────────────────────────────────',
      '  GPT-6.3-Astra high · ~/projects/FlowJEPA · V5 讨论',
      '  ← for agents · esc to interrupt · ? for shortcuts',
    ].join('\n')

    expect(extractStreamingReply(ansi, [prompt(1, '我们来讨论 v5')])).toBe(
      '广义上可以，但“严格来说”需要分开讨论：\n1. Encoder 表征需要区分动态信息\n2. Predictor 时距权重待验证',
    )
  })

  it('extracts a Claude Code streaming reply above its spinner and framed composer', () => {
    const ansi = [
      '❯ 什么时候会有下一步结果',
      '',
      '  Ran 1 shell command',
      '',
      '● 开发题成绩预计今天 12:25–12:50 PM（PT）出来。',
      '',
      '  三个种子都正常，速度稳定。',
      '',
      '✢ Pondering… (18s · ↓ 420 tokens)',
      '────────────────────────────────────────────────────────────',
      '❯ ',
      '────────────────────────────────────────────────────────────',
      '  ⏵⏵ auto mode on · esc to interrupt',
    ].join('\n')

    expect(extractStreamingReply(ansi, [prompt(1, '什么时候会有下一步结果')])).toBe(
      '开发题成绩预计今天 12:25–12:50 PM（PT）出来。\n\n三个种子都正常，速度稳定。',
    )
  })

  it('extracts an Antigravity streaming reply below thought/tool lines', () => {
    const ansi = [
      '────────────────────────────────────────────────────────────',
      '> 总结一下刚才的修复',
      '',
      '○ Thought for 12s (checking files...)',
      '● Ran 2 commands (git diff)',
      '',
      '  本次修复包含两部分：',
      '  - 修复了流式输出期间提前显示 idle 的问题',
      '  - 在 Conversation View 中增加了实时流式预览',
      '⠋ Generating...',
      '────────────────────────────────────────────────────────────',
      '> ',
      '────────────────────────────────────────────────────────────',
      'esc to cancel                               auto · Gemini Neon · high',
    ].join('\n')

    expect(extractStreamingReply(ansi, [prompt(1, '总结一下刚才的修复')])).toBe(
      '本次修复包含两部分：\n- 修复了流式输出期间提前显示 idle 的问题\n- 在 Conversation View 中增加了实时流式预览',
    )
  })

  it('extracts a very long streaming reply whose opening bullet scrolled past the top', () => {
    const ansi = [
      '  第三段继续流式输出中……',
      '',
      '  这里还有一个结论正在生成。',
      '',
      '• Working (42s • esc to interrupt)',
      '────────────────────────────────────────────────────────────',
      '› Ask Codex to do anything',
      '────────────────────────────────────────────────────────────',
    ].join('\n')

    expect(extractStreamingReply(ansi, [reply(1, '上一轮已经完成的旧回复')])).toBe('第三段继续流式输出中……\n\n这里还有一个结论正在生成。')
  })

  it('returns null while running a tool, thinking, or showing a dialog', () => {
    const codexTool = [
      '› check tests',
      '• Ran pytest -q',
      '  └ 12 passed',
      '• Working (5s • esc to interrupt)',
      '────────────────────',
      '› Ask Codex to do anything',
      '────────────────────',
    ].join('\n')
    expect(extractStreamingReply(codexTool, [])).toBeNull()

    const claudeTool = [
      '❯ run tests',
      '● Bash(pytest -q)',
      '  ⎿  12 passed',
      '✢ Working… (5s · ↓ 100 tokens)',
      '────────────────────',
      '❯ ',
      '────────────────────',
    ].join('\n')
    expect(extractStreamingReply(claudeTool, [])).toBeNull()

    const agyRunning = [
      '> debug this',
      '○ Thought for 4s (inspecting)',
      '● Running (python3 test.py) (ctrl+o to expand)',
      '⣻ Running command...',
      '└ Tip: Use /skills to browse skills.',
      '────────────────────',
      '> ',
      '────────────────────',
      'esc to cancel',
    ].join('\n')
    expect(extractStreamingReply(agyRunning, [])).toBeNull()

    const dialog = [
      '› run command',
      '  Would you like to run the following command?',
      '  $ rm -rf build',
      '› 1. Yes, proceed',
      '  2. No',
      '  Press enter to confirm',
    ].join('\n')
    expect(extractStreamingReply(dialog, [])).toBeNull()
  })

  it('suppresses duplicates once the reply is already confirmed in items (even with Markdown formatting)', () => {
    const ansi = [
      '› title?',
      '',
      '• 广义上可以，但严格来说更适合 Unseen Objects。',
      '',
      '────────────────────',
      '› Ask Codex to do anything',
      '────────────────────',
    ].join('\n')

    expect(extractStreamingReply(ansi, [reply(10, '**广义上可以**，但严格来说更适合 `Unseen Objects`。')])).toBeNull()
  })

  it('never echoes an unconfirmed multi-paragraph outgoing prompt as a streaming reply', () => {
    const ansi = [
      '> First paragraph of prompt',
      '',
      '  Second paragraph of prompt',
      '⠋ Thinking...',
      '────────────────────',
      '> ',
      '────────────────────',
    ].join('\n')

    expect(extractStreamingReply(ansi, [], ['First paragraph of prompt\n\nSecond paragraph of prompt'])).toBeNull()
  })

  it('stripAnsi removes CSI and OSC escape sequences cleanly', () => {
    expect(stripAnsi('\x1b]0;title\x07\x1b[38;5;39mhello\x1b[0m\r\n')).toBe('hello\n')
  })
})

describe('ConversationView streamingReply rendering', () => {
  it('renders the streaming reply with a live indicator and removes it cleanly once confirmed', () => {
    const { rerender } = render(<ConversationView items={[prompt(1, 'hello')]} working streamingReply={'First **chunk** streaming now'} />)
    expect(screen.getByText('chunk')).toBeInTheDocument()
    expect(screen.getByText('Streaming…')).toBeInTheDocument()

    rerender(
      <ConversationView items={[prompt(1, 'hello'), reply(2, 'First **chunk** streaming now')]} working={false} streamingReply={null} />,
    )
    expect(screen.queryByText('Streaming…')).toBeNull()
    expect(screen.getByText('chunk')).toBeInTheDocument()
  })
})
