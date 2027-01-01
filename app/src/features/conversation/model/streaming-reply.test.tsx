import { act, render, renderHook, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { ConversationView } from '../components/conversation-view'
import { extractStreamingReply, inspectStreamingReply, stripAnsi } from './streaming-reply'
import { useStreamingReply } from './use-streaming-reply'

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

  it('never leaks Claude Code titled composer border or Monitor/shell status chrome', () => {
    const ansi = [
      '  FourRoom 种子 44 的预热对照也正常，预计下午 1 点左右训完。',
      '',
      '✻ Churned for 9s · done 11:01 AM',
      '',
      '● Monitor event: [Monitor expired after 30m with no events delivered…]',
      '',
      '  Running 1 shell command…',
      '',
      '✽ Prestidigitating…',
      '',
      '─────────────────────────────────────────────────────────── 看一下当前这个项目，特别是 v4 (fork) ─',
      '❯ ',
      '──────────────────────────────────────────────────────────────────────────────────────────',
      '  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt',
    ].join('\n')

    expect(extractStreamingReply(ansi, [reply(1, 'FourRoom 种子 44 的预热对照也正常，预计下午 1 点左右训完。')])).toBeNull()
  })

  it('keeps long replies containing Markdown rules, Unicode tables, and multiple bullets intact', () => {
    const ansi = [
      '› 给我一个完整总结',
      '',
      '• 第一部分：核心指标对比',
      '',
      '  ┌──────────┬──────┐',
      '  │ 方法     │ 成功 │',
      '  ├──────────┼──────┤',
      '  │ 新版     │ 89%  │',
      '  └──────────┴──────┘',
      '',
      '────────────────────────────────────',
      '',
      '• 第二部分：后续计划继续流式输出中',
      '',
      '────────────────────────────────────────────────────────────',
      '› Ask Codex to do anything',
      '────────────────────────────────────────────────────────────',
    ].join('\n')

    const extracted = extractStreamingReply(ansi, [prompt(1, '给我一个完整总结')])
    expect(extracted).toContain('第一部分：核心指标对比')
    expect(extracted).toContain('└──────────┴──────┘')
    expect(extracted).toContain('第二部分：后续计划继续流式输出中')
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
      '  ┌────┬────┐',
      '  │ A  │ B  │',
      '  └────┴────┘',
      '',
      '  这里还有一个结论正在生成。',
      '',
      '• Working (42s • esc to interrupt)',
      '────────────────────────────────────────────────────────────',
      '› Ask Codex to do anything',
      '────────────────────────────────────────────────────────────',
    ].join('\n')

    const extracted = extractStreamingReply(ansi, [reply(1, '上一轮已经完成的旧回复')])
    expect(extracted).toContain('第三段继续流式输出中……')
    expect(extracted).toContain('└────┴────┘')
    expect(extracted).toContain('这里还有一个结论正在生成。')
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
    expect(inspectStreamingReply(dialog, [])).toEqual({ kind: 'none' })
  })

  it('flags missing-composer mid-redraw frames separately from real non-replies', () => {
    const midRedraw = ['  第一段输出', '  第二段继续输出'].join('\n')
    expect(inspectStreamingReply(midRedraw, [])).toEqual({ kind: 'composer_missing' })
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

describe('useStreamingReply stability', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('holds streaming text across transient composer-missing redraws and busy-to-idle handoff until confirmed', () => {
    vi.useFakeTimers()
    const frame1 = ['› hi', '', '• Streaming paragraph one', '────────────────────', '› ', '────────────────────'].join('\n')
    const midRedraw = ['  Streaming paragraph one', '  redrawing composer...'].join('\n')
    const items0 = [prompt(1, 'hi')]
    const outgoing: string[] = []

    const { result, rerender } = renderHook(
      ({ busy, ansi, items }: { busy: boolean; ansi: string; items: ConversationItem[] }) =>
        useStreamingReply(busy, false, ansi, items, outgoing, false),
      { initialProps: { busy: true, ansi: frame1, items: items0 } },
    )
    expect(result.current).toBe('Streaming paragraph one')

    // Transient mid-redraw frame without composer must not flash to null.
    rerender({ busy: true, ansi: midRedraw, items: items0 })
    expect(result.current).toBe('Streaming paragraph one')

    // Transition to idle before transcript arrives holds text seamlessly until confirmed in items.
    rerender({ busy: false, ansi: frame1, items: items0 })
    expect(result.current).toBe('Streaming paragraph one')

    // Once the transcript item arrives, streaming reply clears immediately with zero overlap.
    rerender({ busy: false, ansi: frame1, items: [...items0, reply(2, 'Streaming paragraph one')] })
    expect(result.current).toBeNull()
  })

  it('clears held idle streaming text after the handoff timeout if no transcript item arrives', () => {
    vi.useFakeTimers()
    const frame = ['› hi', '', '• Temporary stream text', '────────────────────', '› ', '────────────────────'].join('\n')
    const items = [prompt(1, 'hi')]
    const outgoing: string[] = []

    const { result, rerender } = renderHook(
      ({ busy }: { busy: boolean }) => useStreamingReply(busy, false, frame, items, outgoing, false),
      { initialProps: { busy: true } },
    )
    expect(result.current).toBe('Temporary stream text')

    rerender({ busy: false })
    expect(result.current).toBe('Temporary stream text')

    act(() => {
      vi.advanceTimersByTime(3100)
    })
    expect(result.current).toBeNull()
  })
})

describe('ConversationView streamingReply rendering', () => {
  it('renders streaming reply directly without a Streaming… badge and swaps cleanly once confirmed', () => {
    const { rerender } = render(<ConversationView items={[prompt(1, 'hello')]} working streamingReply={'First **chunk** arriving now'} />)
    expect(screen.getByText('chunk')).toBeInTheDocument()
    expect(screen.queryByText(/Streaming/i)).toBeNull()
    expect(screen.queryByRole('status')).toBeNull()

    rerender(
      <ConversationView items={[prompt(1, 'hello'), reply(2, 'First **chunk** arriving now')]} working={false} streamingReply={null} />,
    )
    expect(screen.queryByText(/Streaming/i)).toBeNull()
    expect(screen.getByText('chunk')).toBeInTheDocument()
  })
})
