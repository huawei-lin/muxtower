import { act, render, renderHook, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { ConversationView } from '../components/conversation-view'
import { extractStreamingReply, inspectStreamingReply, stitchRawLines, stripAnsi } from './streaming-reply'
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

  it('extracts a Claude Code streaming reply while stripping effort badges and wrapped 2-line tips', () => {
    const ansi = [
      '❯ 什么时候会有下一步结果',
      '',
      '  Ran 1 shell command',
      '',
      '● 开发题成绩预计今天 12:25–12:50 PM（PT）出来。',
      '',
      '  三个种子都正常，速度稳',
      '  定。',
      '',
      '✢ Pondering… (18s · ↓ 420 tokens)',
      '  ⎿  Tip: Use /btw to ask a side question without',
      '     interrupting Claude',
      '                                    ◐ medium · /effort',
      '────────────────────────────────────────────────────────────',
      '❯ ',
      '────────────────────────────────────────────────────────────',
      '  ⏵⏵ auto mode on · esc to interrupt',
    ].join('\n')

    expect(extractStreamingReply(ansi, [prompt(1, '什么时候会有下一步结果')])).toBe(
      '开发题成绩预计今天 12:25–12:50 PM（PT）出来。\n\n三个种子都正常，速度稳定。',
    )
  })

  it('never leaks startup banners, MCP startup notices, titled dividers, or Monitor chrome', () => {
    const agyBanner = [
      '    ▄▀▀▄        Antigravity CLI 1.6.4',
      '   ▀▀▀▀▀▀       ~/projects/muxtower_dev',
      ' ▄▀▀    ▀▀▄',
      '────────────────────────────────────────────────────────',
      '> hello',
      '────────────────────────────────────────────────────────',
    ].join('\n')
    expect(extractStreamingReply(agyBanner, [])).toBeNull()

    const claudeBanner = [
      ' ▐▛███▛█   Claude Code v2.1.356',
      '▝▜██████▀  Opus 5.6 · Claude Pro',
      ' ▝▝   ▝▝   ~/projects/muxtower_dev',
      '',
      "  ✉ You've got mail · a letter from the Claude Code team",
      '                                    ◐ medium · /effort',
      '────────────────────────────────────────────────────────',
      '❯ ',
      '────────────────────────────────────────────────────────',
    ].join('\n')
    expect(extractStreamingReply(claudeBanner, [])).toBeNull()

    const codexBanner = [
      '  >_ OpenAI Codex (v0.179.0)',
      '     ~/projects/muxtower_dev',
      '› hello',
      '• Starting MCP servers (2/3): codex_apps (0s • esc to i…',
      '────────────────────────────────────────────────────────',
      '› Ask Codex to do anything',
      '────────────────────────────────────────────────────────',
    ].join('\n')
    expect(extractStreamingReply(codexBanner, [])).toBeNull()

    const claudeTitledRule = [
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
    expect(extractStreamingReply(claudeTitledRule, [reply(1, 'FourRoom 种子 44 的预热对照也正常，预计下午 1 点左右训完。')])).toBeNull()
  })

  it('returns null when Codex is running indented collapsed tools after earlier commentary', () => {
    const codexMidTool = [
      '• 第一次训练在编译 ViT 时遇到了兼容问题。',
      '    ▸ Ran 9 commands',
      '',
      '• 三个种子的无辅助基线都已跑完，短程对照正在训练。',
      '    ▸ 5 tool calls · Ran ssh -o BatchMode=yes launchpad',
      '',
      '• Working (8m 18s • esc to interrupt)',
      '  └ Tip: Use /keymap to configure keyboard shortcuts.',
      '──────────────────────────────────────────────────────────',
      '› Ask Codex to do anything',
      '──────────────────────────────────────────────────────────',
    ].join('\n')

    expect(extractStreamingReply(codexMidTool, [])).toBeNull()
  })

  it('keeps Codex sticky row-0 prompt replies intact without dropping when row 1 is non-blank', () => {
    const stickyFrame = [
      '› 请直接用中文输出：1）一个二级标题；2）一个3行2列的Ma…',
      '   阶段      核心任务',
      '  ━━━━━━━━  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━',
      '   发布前    复现问题，验证修复，完成全量回归',
      '  ────────  ──────────────────────────────────',
      '   发布后    核对各机版本，检查服务与节点心跳',
      '',
      '  1. 先记录触发问题的环境和步骤。',
      '────────────────────────────────────────────────────────',
      '› Ask Codex to do anything',
      '────────────────────────────────────────────────────────',
    ].join('\n')

    const extracted = extractStreamingReply(stickyFrame, [])
    expect(extracted).toContain('```text')
    expect(extracted).toContain('发布后    核对各机版本，检查服务与节点心跳')
    expect(extracted).toContain('1. 先记录触发问题的环境和步骤。')
  })

  it('unwraps narrow-pane Antigravity CJK wraps and bare bullets into clean Markdown', () => {
    const ansi = [
      '────────────────────────────────────────────────────────────',
      '> 总结一下刚才的修复',
      '',
      '○ Thought for 12s (checking files...)',
      '● Ran 2 commands (git diff)',
      '',
      '  本次修复包含两部分：',
      '  •',
      '  采用渐进式灰度发布策略，降低新版本上线带来的影响面',
      '  。',
      '  • 定期开展阶段复盘会议，持续优化团队研发流程与交付节',
      '  奏。',
      '⠋ Generating...',
      '────────────────────────────────────────────────────────────',
      '> ',
      '────────────────────────────────────────────────────────────',
      'esc to cancel                               auto · Gemini Neon · high',
    ].join('\n')

    expect(extractStreamingReply(ansi, [prompt(1, '总结一下刚才的修复')])).toBe(
      [
        '本次修复包含两部分：',
        '- 采用渐进式灰度发布策略，降低新版本上线带来的影响面。',
        '- 定期开展阶段复盘会议，持续优化团队研发流程与交付节奏。',
      ].join('\n'),
    )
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

  it('deduplicates wrapped CJK, Markdown links, and bullet formatting against confirmed transcript replies', () => {
    const wrappedChinese = [
      '› 免费版限制？',
      '',
      '  Pine 免费版主要是给你体验和轻度使用的，核心限制有 4',
      '  点：',
      '  • 基础免费额度：注册通常送 200',
      '  credits，每天登录自动送 50 credits。',
      '',
      '────────────────────',
      '> ',
      '────────────────────',
    ].join('\n')
    const confirmedChinese = reply(
      10,
      'Pine 免费版主要是给你体验和轻度使用的，核心限制有 4 点：\n\n* **基础免费额度**：注册通常送 **200 credits**，每天登录自动送 50 credits。',
    )
    expect(extractStreamingReply(wrappedChinese, [confirmedChinese])).toBeNull()

    const withLink = [
      '› 预览？',
      '',
      '• 已重新渲染完成。',
      '',
      '  论文首页预览 · 高清矢量 PDF',
      '',
      '────────────────────',
      '› Ask Codex to do anything',
      '────────────────────',
    ].join('\n')
    const confirmedLink = reply(
      11,
      '已重新渲染完成。\n\n[论文首页预览](https://example.com/a.png) · [高清矢量 PDF](https://example.com/a.pdf)',
    )
    expect(extractStreamingReply(withLink, [confirmedLink])).toBeNull()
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

  it('stitches scrolled-off alt-screen prefix lines monotonically', () => {
    const prev = ['标题行：完整总结', '', '- 第一条完整内容', '- 第二条完整内容', '- 第三条正在输']
    const curr = ['- 第一条完整内容', '- 第二条完整内容', '- 第三条正在输出中', '- 第四条新增内容']
    expect(stitchRawLines(prev, curr)).toEqual([
      '标题行：完整总结',
      '',
      '- 第一条完整内容',
      '- 第二条完整内容',
      '- 第三条正在输出中',
      '- 第四条新增内容',
    ])
  })

  it('stripAnsi removes CSI and OSC escape sequences cleanly', () => {
    expect(stripAnsi('\x1b]0;title\x07\x1b[38;5;39mhello\x1b[0m\r\n')).toBe('hello\n')
  })
})

describe('useStreamingReply stability', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('stitches alt-screen scrolled replies monotonically and hands off cleanly to confirmed transcript items', () => {
    vi.useFakeTimers()
    const frame1 = [
      '❯ 总结一下',
      '● 第一段标题',
      '',
      '  - 第一条要点内容',
      '  - 第二条要点内容',
      '                                    ◐ medium · /effort',
      '────────────────────',
      '❯ ',
      '────────────────────',
    ].join('\n')
    const frame2 = [
      '  - 第一条要点内容',
      '  - 第二条要点内容',
      '  - 第三条新增内容',
      '                                    ◐ medium · /effort',
      '────────────────────',
      '❯ ',
      '────────────────────',
    ].join('\n')
    const midRedraw = ['  - 第二条要点内容', '  redrawing...'].join('\n')
    const items0 = [prompt(1, '总结一下')]
    const outgoing: string[] = []

    const { result, rerender } = renderHook(
      ({ busy, ansi, items }: { busy: boolean; ansi: string; items: ConversationItem[] }) =>
        useStreamingReply(busy, false, ansi, items, outgoing, false),
      { initialProps: { busy: true, ansi: frame1, items: items0 } },
    )
    expect(result.current).toContain('第一段标题')
    expect(result.current).toContain('第二条要点内容')

    // Alt-screen scrolls `第一段标题` off row 0 -> stitched output keeps the title AND adds item 3.
    act(() => {
      vi.advanceTimersByTime(200)
    })
    rerender({ busy: true, ansi: frame2, items: items0 })
    expect(result.current).toContain('第一段标题')
    expect(result.current).toContain('第三条新增内容')

    // Transient mid-redraw frame without composer must not flash to null.
    rerender({ busy: true, ansi: midRedraw, items: items0 })
    expect(result.current).toContain('第一段标题')
    expect(result.current).toContain('第三条新增内容')

    // Transition to idle holds stitched reply seamlessly until transcript confirms it.
    rerender({ busy: false, ansi: frame2, items: items0 })
    expect(result.current).toContain('第一段标题')

    // Once confirmed in items, clears immediately.
    rerender({
      busy: false,
      ansi: frame2,
      items: [...items0, reply(2, '第一段标题\n\n- 第一条要点内容\n- 第二条要点内容\n- 第三条新增内容')],
    })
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
