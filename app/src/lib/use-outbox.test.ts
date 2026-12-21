import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ConversationItem } from './api/types'
import { CONFIRM_MS, GRACE_MS, useOutbox } from './outbox'
import { useOutgoing } from './use-outbox'

beforeEach(() => {
  vi.useFakeTimers()
  useOutbox.setState({ sent: {} })
})
afterEach(() => vi.useRealTimers())

it('shows a sent message until its conversation has it, and says so when it waits too long', () => {
  let items: ConversationItem[] = [{ seq: 1, kind: 'prompt', text: 'hi' }]
  let working = false // sent to an idle session, which starts working on it
  const { result, rerender } = renderHook(() => useOutgoing('nas', 's1', items, working))
  let first!: { sent: () => void }
  act(() => {
    first = result.current.track!('hi')
  })
  expect(result.current.pending.map((m) => m.state)).toEqual(['sending']) // the earlier "hi" is not it
  working = true
  rerender()
  act(() => first.sent())
  expect(result.current.pending.map((m) => m.state)).toEqual(['waiting'])

  working = false
  rerender()
  act(() => result.current.track!('again').sent())
  working = true
  rerender()
  items = [...items, { seq: 2, kind: 'prompt', text: 'hi' }]
  rerender()
  expect(result.current.pending.map((m) => m.text)).toEqual(['again'])
  expect(useOutbox.getState().sent['nas/s1']?.map((m) => m.seq)).toEqual([2, undefined]) // kept, as confirmed

  act(() => vi.advanceTimersByTime(CONFIRM_MS))
  expect(result.current.pending.map((m) => m.state)).toEqual(['unconfirmed'])
  act(() => result.current.dismiss(result.current.pending[0]!.id))
  expect(result.current.pending).toEqual([])
  expect(useOutbox.getState().sent['nas/s1']).toBeUndefined() // all confirmed or put away: dropped
})

it('tracks nothing until the conversation is loaded', () => {
  const { result } = renderHook(() => useOutgoing('nas', 's1', undefined))
  expect(result.current.track).toBeUndefined()
})

it('queues what is sent while the agent works, confirms it when recorded, and says when it did not go in', () => {
  let items: ConversationItem[] = [{ seq: 1, kind: 'reply', text: 'working…' }]
  let working = true
  const { result, rerender } = renderHook(() => useOutgoing('nas', 's1', items, working))
  act(() => result.current.track!('first, pasted\n\ntext').sent())
  act(() => result.current.track!('second').sent())
  expect(result.current.pending.map((m) => m.state)).toEqual(['queued', 'queued'])

  // The agent took the first in, recorded with the tags it puts around pasted text.
  items = [...items, { seq: 2, kind: 'prompt', text: '<pasted_content id="x1">\nfirst, pasted\ntext\n</pasted_content id="x1">' }]
  rerender()
  expect(result.current.pending.map((m) => m.text)).toEqual(['second'])

  // Then stopped (interrupted: its queue cleared) without the second.
  working = false
  rerender()
  expect(result.current.pending.map((m) => m.state)).toEqual(['waiting']) // never "queued" while idle
  act(() => vi.advanceTimersByTime(GRACE_MS))
  expect(result.current.pending.map((m) => m.state)).toEqual(['undelivered'])
})

it('in a long conversation, shown once whichever comes first: its prompt or its request answered', () => {
  // Thousands of items, as an owner's long session; the prompt a short message.
  const long: ConversationItem[] = Array.from({ length: 3000 }, (_, i) => ({ seq: (i + 1) * 16, kind: 'reply', text: `r${i}` }))
  let items = long
  let working = true
  const { result, rerender } = renderHook(() => useOutgoing('nas', 's1', items, working))

  // The prompt lands before the request is answered (the agent took it in at once).
  let early!: { sent: () => void }
  act(() => void (early = result.current.track!('ship it no')))
  expect(result.current.pending.map((m) => m.state)).toEqual(['sending'])
  items = [...items, { seq: 48_016, kind: 'prompt', text: 'ship it no' }]
  rerender()
  expect(result.current.pending).toEqual([]) // the conversation's own now
  act(() => early.sent())
  expect(result.current.pending).toEqual([]) // and the answer brings no bubble back

  // The request is answered first, then the turn ends, then the prompt lands.
  act(() => result.current.track!('and tag it').sent())
  expect(result.current.pending.map((m) => m.state)).toEqual(['queued'])
  working = false
  rerender()
  expect(result.current.pending.map((m) => m.state)).toEqual(['waiting']) // idle: never "queued"
  items = [...items, { seq: 48_032, kind: 'prompt', text: 'and tag it' }, { seq: 48_048, kind: 'reply', text: 'tagged' }]
  rerender()
  expect(result.current.pending).toEqual([])
})

it('clears the pending bubble when an agent strips zero-width characters from a quoted math prompt', () => {
  let items: ConversationItem[] = [{ seq: 10, kind: 'reply', text: 'formula reply' }]
  let working = false
  const { result, rerender } = renderHook(() => useOutgoing('nas', 's1', items, working))
  act(() => result.current.track!('> x\n> \u200b\n> y\n\nquestion?').sent())
  working = true
  rerender()
  expect(result.current.pending.map((m) => m.state)).toEqual(['waiting'])

  items = [...items, { seq: 11, kind: 'prompt', text: '> x\n> \n> y\n\nquestion?' }, { seq: 12, kind: 'reply', text: 'answer!' }]
  working = false
  rerender()
  expect(result.current.pending).toEqual([])
  act(() => vi.advanceTimersByTime(GRACE_MS * 2))
  expect(result.current.pending).toEqual([])
})

it.each([true, false])('reserves the exact echo across rerenders (strut sent first: %s)', (first) => {
  const strut = '> x\n> \u200b\n> y'
  const clean = '> x\n> \n> y'
  let items: ConversationItem[] = [{ seq: 1, kind: 'prompt', text: clean }]
  const { result, rerender } = renderHook(() => useOutgoing('d', 's', items))
  act(() => {
    for (const text of first ? [strut, clean] : [clean, strut]) result.current.track!(text).sent()
  })
  expect(result.current.pending).toHaveLength(2)
  items = [...items, { seq: 2, kind: 'prompt', text: clean }]
  rerender()
  expect(result.current.pending.map((m) => m.text)).toEqual([strut])
  items = [...items, { seq: 3, kind: 'reply', text: 'ok' }]
  rerender()
  expect(result.current.pending.map((m) => m.text)).toEqual([strut])
  items = [...items, { seq: 4, kind: 'prompt', text: clean }]
  rerender()
  expect(result.current.pending).toEqual([])
})

it('lets a delivered command the conversation never records go, where the session confirms its Enter', () => {
  // `submit_checked`: an Enter not taken would be the session's own `unsent`. A local command is recorded as no prompt (Claude Code's `local_command` event; Codex writes none).
  const items: ConversationItem[] = [{ seq: 1, kind: 'reply', text: 'done' }]
  let working = false
  const { result, rerender } = renderHook(() => useOutgoing('nas', 's1', items, working, false, ['!'], true))
  let command!: { sent: () => void }
  act(() => void (command = result.current.track!('/model opus')))
  expect(result.current.pending.map((m) => m.state)).toEqual(['sending']) // on its way: shown as such
  act(() => command.sent())
  expect(result.current.pending).toEqual([])
  expect(useOutbox.getState().sent['nas/s1']).toBeUndefined()
  act(() => vi.advanceTimersByTime(GRACE_MS + CONFIRM_MS))
  expect(result.current.pending).toEqual([]) // never "not sent" later
  expect(items).toHaveLength(1) // and nothing added to the conversation

  // A line its prompt runs in its shell (a declared shell prefix) likewise.
  act(() => result.current.track!('  !git status').sent())
  expect(result.current.pending).toEqual([])

  // Sent while the agent works: it waits in its queue until the agent stops, then it ran.
  working = true
  rerender()
  act(() => result.current.track!('/compact').sent())
  expect(result.current.pending.map((m) => [m.text, m.state])).toEqual([['/compact', 'queued']])
  working = false
  rerender()
  expect(result.current.pending).toEqual([])
  expect(useOutbox.getState().sent['nas/s1']).toBeUndefined()
})

it('keeps a command whose request failed, said not sent with its reason', () => {
  const { result } = renderHook(() => useOutgoing('nas', 's1', [], false))
  act(() => result.current.track!('/compact').failed(new Error('Its input box holds text')))
  expect(result.current.pending.map((m) => [m.text, m.state, m.failed])).toEqual([['/compact', 'failed', 'Its input box holds text']])
  act(() => vi.advanceTimersByTime(GRACE_MS + CONFIRM_MS))
  expect(result.current.pending.map((m) => m.state)).toEqual(['failed'])
})

it('still waits for an echoed message: a path or a prefix the runtime does not declare is a prompt', () => {
  const { result } = renderHook(() => useOutgoing('nas', 's1', [], false, false, ['!'], true))
  act(() => result.current.track!('/tmp/notes.md has the plan').sent())
  act(() => result.current.track!('$ not a shell line here').sent())
  expect(result.current.pending.map((m) => m.state)).toEqual(['waiting', 'waiting'])
  act(() => vi.advanceTimersByTime(GRACE_MS))
  expect(result.current.pending.map((m) => m.state)).toEqual(['undelivered', 'undelivered']) // not gone in: said so
})

it.each([
  ['a session that does not confirm its Enter', false],
  ['an older daemon (no submit_checked)', undefined],
])('waits for a command as for any message on %s: not echoed, it is said not delivered', (_, checked) => {
  // Nothing tells its Enter was taken (OpenCode, Antigravity: no submit check), so only the conversation can.
  const { result } = renderHook(() => useOutgoing('nas', 's1', [], false, false, ['!'], checked))
  act(() => result.current.track!('/compact').sent())
  act(() => result.current.track!('!ls').sent())
  expect(result.current.pending.map((m) => m.state)).toEqual(['waiting', 'waiting'])
  act(() => vi.advanceTimersByTime(GRACE_MS))
  expect(result.current.pending.map((m) => [m.text, m.state])).toEqual([
    ['/compact', 'undelivered'],
    ['!ls', 'undelivered'],
  ])
})
