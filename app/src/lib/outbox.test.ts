import { describe, expect, it, vi } from 'vitest'
import type { ConversationItem } from './api/types'
import { CONFIRM_MS, GRACE_MS, confirmed, isUnechoed, newestSeq, ranCommands, stateOf, useOutbox, type Outgoing } from './outbox'

const prompt = (seq: number, text: string): ConversationItem => ({ seq, kind: 'prompt', text })
const reply = (seq: number): ConversationItem => ({ seq, kind: 'reply', text: 'ok' })
const message = (id: string, text: string, afterSeq: number, sending = false): Outgoing => ({ id, text, afterSeq, sentAt: 0, sending })

describe('confirmed', () => {
  it('is confirmed by a later prompt with its text, not by the same words said before', () => {
    const items = [prompt(1, 'continue'), reply(2)]
    expect(confirmed([message('a', 'continue', 2)], items)).toEqual(new Map())
    expect(confirmed([message('a', 'continue', 2)], [...items, prompt(3, 'continue')])).toEqual(new Map([['a', 3]]))
  })

  it('reads text spaced otherwise as the same, and lets each prompt confirm one message', () => {
    const sent = [message('a', 'go on', 0), message('b', 'go on', 0)]
    expect(confirmed(sent, [prompt(1, '  go\non ')])).toEqual(new Map([['a', 1]]))
    expect(confirmed(sent, [prompt(1, 'go on'), prompt(2, 'go on')])).toEqual(
      new Map([
        ['a', 1],
        ['b', 2],
      ]),
    )
  })

  it('reads pasted text as typed: wrapped in tags, or kept only as a placeholder', () => {
    const text = 'Please look at this:\n\nfirst line\n\n  second line'
    const wrapped = 'Please look at this:\n\n<pasted_content id="ab12">\nfirst line\n\nsecond line\n</pasted_content id="ab12">'
    expect(confirmed([message('a', text, 0)], [prompt(1, wrapped)])).toEqual(new Map([['a', 1]]))
    expect(confirmed([message('a', text, 0)], [prompt(1, 'Please look at this: [Pasted text #1 +3 lines]')])).toEqual(new Map([['a', 1]]))
    expect(confirmed([message('a', 'first', 0)], [prompt(1, '[Pasted text #1]')])).toEqual(new Map([['a', 1]]))
  })

  it('takes queued messages in order, and leaves them for a prompt typed some other way', () => {
    const sent = [message('a', 'run the tests', 0), message('b', 'then deploy', 0)]
    expect(confirmed(sent, [prompt(1, 'what is the weather')])).toEqual(new Map()) // typed in the terminal
    expect(confirmed(sent, [prompt(1, 'what is the weather'), prompt(2, 'run the tests')])).toEqual(new Map([['a', 2]]))
    expect(confirmed(sent, [prompt(2, 'run the tests'), prompt(3, 'then deploy')])).toEqual(
      new Map([
        ['a', 2],
        ['b', 3],
      ]),
    )
  })

  it('after /clear, finds a message in the new conversation, whose seqs start again', () => {
    const before = [prompt(16, 'Plan the launch'), reply(32), prompt(9000, 'and the budget?'), reply(9016)]
    const sent = [message('a', '/clear', newestSeq(before))]
    expect(confirmed(sent, before)).toEqual(new Map())
    expect(confirmed(sent, [prompt(32, '/clear')])).toEqual(new Map([['a', 32]])) // no "not sent" left from before
    expect(confirmed([message('a', 'hi', 0)], [prompt(32, '/clear')])).toEqual(new Map()) // a later message waits
  })

  it('does not take a prompt that confirmed one message for another', () => {
    const sent = [{ ...message('a', 'hi', 1), seq: 2 }, message('b', 'again', 1)]
    expect(confirmed(sent, [prompt(1, 'hi'), prompt(2, 'hi')])).toEqual(new Map())
  })

  it('accepts stripped math struts only on otherwise blank quote lines', () => {
    const quoted = '> 𝑧\n> 𝑡\n> \u200b\n> next\n\nquestion?'
    const clean = quoted.replace('\u200b', '')
    const sent = [message('a', quoted, 1)]
    expect(confirmed(sent, [prompt(2, clean)])).toEqual(new Map([['a', 2]]))
    expect(confirmed(sent, [prompt(1, clean)])).toEqual(new Map())
    expect(confirmed(sent, [prompt(2, clean + '[Image #1]')])).toEqual(new Map())
    expect(confirmed([message('b', '\u200b', 0)], [prompt(1, '')])).toEqual(new Map())
  })

  it('preserves meaningful Unicode and control characters', () => {
    for (const char of ['\u200b', '\u200c', '\u200d', '\u2060', '\u2067', '\u202e', '\u0001', '\u00ad']) {
      expect(confirmed([message('a', '> a' + char + 'b', 0)], [prompt(1, '> ab')])).toEqual(new Map())
      expect(confirmed([message('a', '> ' + char, 0)], [prompt(1, '>')])).toEqual(new Map())
    }
    expect(confirmed([message('a', 'cafe\u0301', 0)], [prompt(1, 'café')])).toEqual(new Map())
  })

  it('reserves later exact echoes before considering earlier relaxed ones', () => {
    const text = '> x\n> \u200b\n> y'
    for (const earlier of [text.replace('\u200b', ''), text + ' ', '[Pasted text #1]']) {
      expect(confirmed([message('a', text, 0)], [prompt(1, earlier), prompt(2, text)])).toEqual(new Map([['a', 2]]))
    }
  })

  it('leaves ambiguous struts and placeholders pending and takes identical sends in order', () => {
    const one = message('a', '> x\n> \u200b\n> y', 0)
    const two = message('b', '> x\n> \u200b\u200b\n> y', 0)
    const clean = prompt(1, '> x\n>\n> y')
    expect(confirmed([one, two], [clean])).toEqual(new Map())
    expect(confirmed([one, two], [prompt(1, '[Pasted text #1]')])).toEqual(new Map())
    expect(confirmed([one, { ...one, id: 'b' }], [clean])).toEqual(new Map([['a', 1]]))
  })

  it('confirms queued messages coalesced with a teammate task or another queued prompt', () => {
    const replyText =
      '> 如果想让它更接近实时，有两个做法\n> 轻量方案（推荐，几乎零成本）\n\n还有更好的办法获取吗？例如房间如果有任何活动应该都可以算有房间吧？'
    const mergedWithTask = prompt(
      12224,
      '[muxtower task from Helper · mac~abc] Completed Grafana updates.\n### Cleanup\n- Closed tab.\n' + replyText,
    )
    expect(confirmed([message('q1', replyText, 12133)], [mergedWithTask])).toEqual(new Map([['q1', 12224]]))

    // Two distinct owner messages coalesced by the agent into one prompt both confirm.
    const mergedTwo = prompt(5, 'run the tests\nthen deploy')
    expect(confirmed([message('a', 'run the tests', 0), message('b', 'then deploy', 0)], [mergedTwo])).toEqual(
      new Map([
        ['a', 5],
        ['b', 5],
      ]),
    )

    // Duplicate identical sends only consume as many matching whole-line occurrences as appear in the prompt.
    const once = prompt(6, '[muxtower task from Helper · s1] done\ngo on')
    expect(confirmed([message('a', 'go on', 0), message('b', 'go on', 0)], [once])).toEqual(new Map([['a', 6]]))

    // Substring matches inside another line never falsely confirm.
    const unrelated = prompt(7, '[muxtower task from Helper · s1] done\nlook at this')
    expect(confirmed([message('a', 'ok', 0)], [unrelated])).toEqual(new Map())
  })
})

it('is queued while the agent works, and not delivered a moment after it stopped without it', () => {
  const queued = { ...message('a', 'x', 0), sentAt: 1000, queued: true }
  expect(stateOf(queued, CONFIRM_MS * 5, null)).toBe('queued') // still working: still in its queue
  expect(stateOf(queued, 5000, 4000)).toBe('waiting') // stopped a moment ago: no longer queued, it may yet be recorded
  expect(stateOf(queued, CONFIRM_MS + 2000, CONFIRM_MS + 1500)).toBe('unconfirmed') // never said queued while idle
  expect(stateOf(queued, 4000 + GRACE_MS, 4000)).toBe('undelivered')
  expect(stateOf(message('a', 'x', 0), GRACE_MS, 0)).toBe('undelivered') // sent to an idle session that never took it
  expect(stateOf(message('a', 'x', 0, true), GRACE_MS * 9, 0)).toBe('sending')
})

it('is sending, then waiting, then unconfirmed after a minute', () => {
  expect(stateOf(message('a', 'x', 0, true), CONFIRM_MS * 2)).toBe('sending')
  expect(stateOf(message('a', 'x', 0), CONFIRM_MS - 1)).toBe('waiting')
  expect(stateOf(message('a', 'x', 0), CONFIRM_MS)).toBe('unconfirmed')
  expect(newestSeq(undefined)).toBe(-1)
  expect(newestSeq([prompt(4, 'a'), reply(9)])).toBe(9)
})

it('held for a dialog: waiting while it shows, however long; once gone, waited for from then (release)', () => {
  const held: Outgoing = { ...message('a', 'x', 0), held: true }
  expect(stateOf(held, GRACE_MS * 50, 0, true)).toBe('held') // never "not delivered" while the dialog shows
  const released: Outgoing = { ...held, held: false, sentAt: 100_000 } // the dialog gone (`release`)
  expect(stateOf(released, 100_000 + 1000, 100_000, false)).toBe('waiting') // typed in now
  expect(stateOf(released, 100_000 + GRACE_MS, 100_000, false)).toBe('undelivered') // and not taken in
  expect(stateOf(message('b', 'y', 0), GRACE_MS, 0, true)).toBe('undelivered') // not held: as before
})

it('release: what was held is waited for from now, the rest as it was', () => {
  useOutbox.setState({ sent: { k: [{ ...message('a', 'x', 0), held: true }, message('b', 'y', 0)] } })
  useOutbox.getState().release('k')
  const [a, b] = useOutbox.getState().sent.k!
  expect(a!.held).toBe(false)
  expect(a!.sentAt).toBeGreaterThan(0)
  expect(b!.sentAt).toBe(0)
})

it('never takes a failed message for a prompt with its words: it was not sent', () => {
  const failed = { id: 'a', text: 'ok', sentAt: 0, afterSeq: 0, sending: false, failed: 'No answer from the daemon' }
  expect(confirmed([failed], [{ seq: 1, kind: 'prompt', text: 'ok' }]).size).toBe(0)
  expect(stateOf(failed, 0)).toBe('failed')
})

it('a conversation started again: the slash commands sent before it was first seen went in, nothing else', () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  try {
    const key = 'd/clear'
    const { add, settle } = useOutbox.getState()
    vi.setSystemTime(new Date('2026-12-10T12:00:01Z'))
    for (const text of ['/clear', 'and the budget?']) settle(key, add(key, text, 9000))
    vi.setSystemTime(new Date('2026-12-10T12:00:02Z')) // the stream's frame names the new conversation
    ranCommands(key, 'two', Date.now())
    expect(useOutbox.getState().sent[key]?.map((m) => m.text)).toEqual(['and the budget?'])
    vi.setSystemTime(new Date('2026-12-10T12:00:03Z'))
    settle(key, add(key, '/model opus', 9000)) // sent right after, before the conversation was read again
    vi.setSystemTime(new Date('2026-12-10T12:00:04Z')) // the read that follows names it too: first seen before
    ranCommands(key, 'two', Date.now())
    expect(useOutbox.getState().sent[key]?.map((m) => m.text)).toEqual(['and the budget?', '/model opus'])
  } finally {
    vi.useRealTimers()
  }
})

it('isUnechoed: a slash command or a line starting with a declared shell prefix, told by its own words', () => {
  expect(isUnechoed('/compact')).toBe(true)
  expect(isUnechoed(' /model opus')).toBe(true)
  expect(isUnechoed('!ls', ['!'])).toBe(true)
  expect(isUnechoed('!ls')).toBe(false) // no prefix declared: a prompt
  expect(isUnechoed('/tmp/a.md is the file', ['!'])).toBe(false) // a path is no command
  expect(isUnechoed('run it! now', ['!'])).toBe(false)
  expect(isUnechoed('x', [''])).toBe(false)
})

it('confirms image-only, image+text, and file-attached outgoing messages across agent prompt formats', () => {
  const img = { id: 'img-1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }
  const sent = [
    { id: 't1', text: 'check garage', sentAt: 0, afterSeq: 0, sending: false },
    { id: 'img-only-1', text: '', images: [img], sentAt: 0, afterSeq: 0, sending: false },
    { id: 'img-only-2', text: '', images: [img], sentAt: 0, afterSeq: 0, sending: false },
    { id: 'img-text', text: 'this one', images: [img], sentAt: 0, afterSeq: 0, sending: false },
    { id: 'file-only', text: '', files: ['spec.pdf'], attachments: ['a1'], sentAt: 0, afterSeq: 0, sending: false },
  ]
  const items = [
    { seq: 1, kind: 'prompt' as const, text: 'check garage' },
    { seq: 2, kind: 'prompt' as const, text: '[Image]', media: [{ source: 'file' as const, kind: 'image' as const, path: 'a.png' }] },
    { seq: 3, kind: 'prompt' as const, text: '', media: [{ source: 'inline' as const, kind: 'image' as const, index: 0 }] },
    { seq: 4, kind: 'prompt' as const, text: 'this one', media: [{ source: 'file' as const, kind: 'image' as const, path: 'b.png' }] },
    { seq: 5, kind: 'prompt' as const, text: '/tmp/attachments/spec.pdf' },
  ]
  const done = confirmed(sent, items)
  expect(done).toEqual(
    new Map([
      ['t1', 1],
      ['img-only-1', 2],
      ['img-only-2', 3],
      ['img-text', 4],
      ['file-only', 5],
    ]),
  )
})
