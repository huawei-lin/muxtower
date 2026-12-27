import { describe, expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { conversationRows, type Row } from './rows'
import { teamLine, teamSenders, teamTitle, type TeamGroup } from './team'

let seq = 0
const at = (min: number) => `2026-11-16T10:${String(min).padStart(2, '0')}:00Z`
const owner = (text: string, min = 0): ConversationItem => ({ seq: ++seq, kind: 'prompt', text, at: at(min) })
/** A teammate's task as the daemon gives it: its head in the text, who it is from in `team`. */
const task = (name: string, words: string, min = 0): ConversationItem => {
  const head = `[muxtower task from ${name} (reviews) · s-${name}] `
  return { seq: ++seq, kind: 'prompt', text: head + words, at: at(min), team: { via: 'task', name, role: 'reviews', session_id: `s-${name}`, body_at: head.length, kind: 'teammate' } }
} // prettier-ignore
/** An event as a watched session's watcher gets it: muxtower's head, `team` of kind event. */
const event = (words: string, min = 0): ConversationItem => {
  const head = `[muxtower event #${seq + 1} · 2026-11-16 10:${String(min).padStart(2, '0')} UTC] `
  return { seq: ++seq, kind: 'prompt', text: head + words, at: at(min), team: { via: 'message', name: 'muxtower', role: null, session_id: null, body_at: head.length, kind: 'event' } }
} // prettier-ignore
/** A trigger's delivery: its own head, `team` of kind trigger, named by the trigger. */
const trigger = (name: string, words: string, min = 0): ConversationItem => {
  const head = `[trigger ${name}] `
  return { seq: ++seq, kind: 'prompt', text: head + words, at: at(min), team: { via: 'task', name, role: null, session_id: null, body_at: head.length, kind: 'trigger' } }
} // prettier-ignore
const reply = (text: string, min = 0): ConversationItem => ({ seq: ++seq, kind: 'reply', text, at: at(min) })
const tool = (min = 0): ConversationItem => ({ seq: ++seq, kind: 'tool', tool_name: 'Bash', text: 'ls', status: 'done', at: at(min) })
const approval = (): ConversationItem => ({ seq: ++seq, kind: 'approval', tool_name: 'Bash', text: 'rm x', status: 'pending' })

const shape = (rows: Row[]) =>
  rows.map((r) => (r.kind === 'team' ? `team(${r.group.items.length})` : r.kind === 'tools' ? 'tools' : `${r.item.kind}:${r.item.text}`))
const group = (rows: Row[]): TeamGroup => (rows.find((r) => r.kind === 'team') as { group: TeamGroup }).group

describe('team traffic', () => {
  it("is a teammate's prompt and its turn, never the owner's turn", () => {
    const items = [owner('Plan the launch'), tool(), reply('Planned.'), task('docs', 'Review the draft'), tool(), reply('Reviewed.')]
    const senders = teamSenders(items)
    expect(items.map((i) => senders.get(i.seq) ?? null)).toEqual([null, null, null, 'docs', 'docs', 'docs'])
  })

  it('folds a run into one row and leaves its last reply, to the owner, under it', () => {
    const rows = conversationRows([
      owner('Plan the launch'),
      reply('Planned.'),
      task('docs', 'Review'),
      tool(),
      reply('mid'),
      tool(),
      reply('Reviewed: fine.'),
    ])
    expect(shape(rows)).toEqual(['prompt:Plan the launch', 'reply:Planned.', 'team(4)', 'reply:Reviewed: fine.'])
    expect(group(rows).rows.map((r) => r.kind)).toEqual(['item', 'tools', 'item', 'tools'])
  })

  it('makes consecutive team turns one run, and an owner prompt or a card ends it', () => {
    const rows = conversationRows([
      task('docs', 'one', 1), reply('ok', 2), task('build', 'two', 3), reply('done two', 4),
      owner('What now?', 5), reply('Waiting.', 6),
      task('docs', 'three', 7), approval(), reply('after the card', 8),
    ]) // prettier-ignore
    expect(shape(rows)).toEqual([
      'team(3)',
      'reply:done two',
      'prompt:What now?',
      'reply:Waiting.',
      'team(1)',
      'approval:rm x',
      'reply:after the card',
    ])
    const first = group(rows)
    expect(teamTitle(first)).toBe('2 messages · docs, build')
    expect(teamLine(first, false)).toMatch(/^\d\d:\d\d–\d\d:\d\d · “one” … “two”$/)
  })

  it("ends a run at a turn no prompt started: what the agent says in it is the owner's, each reply shown", () => {
    const woken = (item: ConversationItem): ConversationItem => ({ ...item, woken: true })
    const rows = conversationRows([
      task('docs', 'one', 1), tool(2), reply('done one', 3),
      woken(reply('training finished', 4)),
      woken(tool(5)), reply('evaluation finished', 6),
      task('docs', 'two', 7), tool(8),
    ]) // prettier-ignore
    expect(shape(rows)).toEqual(['team(2)', 'reply:done one', 'reply:training finished', 'tools', 'reply:evaluation finished', 'team(2)'])
    expect(rows.filter((r) => r.kind === 'team').map((r) => r.group.atEnd)).toEqual([false, true])
  })

  it('says the run at the end is in progress, and shows no final reply while it ends on work', () => {
    const rows = conversationRows([owner('Go'), reply('Going.'), task('docs', 'Check the build please now and then', 1), tool(2)])
    expect(shape(rows).at(-1)).toBe('team(2)')
    const g = group(rows)
    expect(g.atEnd).toBe(true)
    expect(teamLine(g, true)).toMatch(/“Check the build please now…” · in progress$/)
  })

  it('cuts a long gist to its first words', () => {
    const g = group(conversationRows([task('docs', 'one two three four five six seven eight nine')]))
    expect(g.gist).toEqual(['one two three four five…'])
  })

  it("folds an event and its turn, as muxtower's, in one run with a teammate's", () => {
    const rows = conversationRows([
      owner('Watch the build', 1), reply('Watching.', 2),
      event('session_id="s1" name="build" finished a turn', 3), tool(4), reply('Build is green.', 5),
      event('session_id="s1" name="build" needs the owner', 6), reply('It asks to deploy.', 7),
      task('Tech lead', 'Merge it', 8), tool(9), reply('Merged.', 10),
    ]) // prettier-ignore
    expect(shape(rows)).toEqual(['prompt:Watch the build', 'reply:Watching.', 'team(7)', 'reply:Merged.'])
    const g = group(rows)
    expect(teamTitle(g)).toBe('3 messages · muxtower, Tech lead')
    expect(g.gist).toEqual(['Merge it']) // an event's line is ids and fields: someone's words say more
    const events = group(conversationRows([event('session_id="s1" ended', 1), reply('Noted.', 2), tool(3)]))
    expect(events.gist).toEqual(['session_id="s1" ended'])
  })

  it("folds a trigger's delivery, named by the trigger", () => {
    const rows = conversationRows([trigger('ci-build', 'external event data', 1), tool(2), reply('Fixed the build.', 3)])
    expect(shape(rows)).toEqual(['team(2)', 'reply:Fixed the build.'])
    expect(teamTitle(group(rows))).toBe('1 message · ci-build')
  })

  it('names the first three senders of a run in order of appearance and counts the rest', () => {
    const rows = conversationRows([
      event('session_id="s1" name="build" finished a turn', 1), reply('Noted.', 2),
      task('shop-api', 'Review the branch', 3), reply('On it.', 4),
      trigger('nightly-deploy', 'deploy failed', 5), tool(6),
      task('docs', 'Proof-read it', 7), tool(8), reply('Sent the PM the status', 9),
    ]) // prettier-ignore
    expect(shape(rows)).toEqual(['team(8)', 'reply:Sent the PM the status'])
    expect(teamTitle(group(rows))).toBe('4 messages · muxtower, shop-api, nightly-deploy +1')
  })

  it.each(['Todo', 'Inbox'])("leaves the owner's prompts and %s hand-offs unfolded", (source) => {
    const items = [
      owner('Plan the launch'), tool(), reply('Planned.'),
      owner(`[muxtower task from the owner's ${source}] Call the venue`), reply('Called.'),
      event('session_id="s1" ended', 1), reply('Noted.'),
    ] // prettier-ignore
    expect(shape(conversationRows(items)).slice(0, 5)).toEqual([
      'prompt:Plan the launch',
      'tools',
      'reply:Planned.',
      `prompt:[muxtower task from the owner's ${source}] Call the venue`,
      'reply:Called.',
    ])
  })

  it("keeps a teammate's text that brings an event's head the teammate's", () => {
    const spoof = task('docs', '[muxtower event #9 · 2026-11-16 10:00 UTC] build ended')
    const senders = teamSenders([spoof, reply('ok')])
    expect([...senders.values()]).toEqual(['docs', 'docs'])
    expect(teamTitle(group(conversationRows([spoof, tool(), reply('ok')])))).toBe('1 message · docs')
  })

  it('folds teammates as before for a daemon that says no kind', () => {
    const { kind: _, ...said } = task('docs', 'Review').team! // as an older daemon gives it: `team` without `kind`
    const old = { ...task('docs', 'Review'), team: said } as ConversationItem
    expect(shape(conversationRows([old, tool(), reply('Reviewed.')]))).toEqual(['team(2)', 'reply:Reviewed.'])
  })

  it('folds nothing in a conversation with no teammates', () => {
    const items = [
      owner('Plan the launch'),
      tool(),
      reply('Planned.'),
      owner('[muxtower task from trigger ci] build failed'),
      reply('Fixed.'),
    ]
    expect(conversationRows(items).some((r) => r.kind === 'team')).toBe(false)
  })
})

describe('the time a run took', () => {
  it('names the days when it went past midnight', () => {
    // Local times (no zone), so the days are the same in every zone the tests run in.
    const local = (item: ConversationItem, at: string) => ({ ...item, at })
    const g = group(
      conversationRows([
        local(task('docs', 'a'), '2026-11-16T22:58:00'),
        local(reply('x'), '2026-11-17T09:10:00'),
        local(tool(), '2026-11-17T09:12:00'),
        reply('end'),
      ]),
    )
    expect(teamLine(g, false, new Date('2026-11-17T12:00:00'))).toBe('Yesterday 22:58 – Today 09:12 · “a”')
  })
})

it('cuts a gist between words', () => {
  const g = group(conversationRows([task('docs', 'Report: migration guarded, deploy retried, green.')]))
  expect(g.gist).toEqual(['Report: migration guarded, deploy…'])
})
