import { renderHook } from '@testing-library/react'
import { act } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { resetDiagnostics, snapshot } from '@/lib/diagnostics'
import { daemonKey, queryClient } from '@/lib/query'
import { useDaemonStreams, WHOLE_LATE_MS } from './streams'
import type { Session } from './types'

/** The page's streams over a socket of the test's own: what is really sent, and frames as they really come. */
class FakeSocket {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  static made: FakeSocket[] = []
  readyState = FakeSocket.CONNECTING
  sent: string[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  constructor() {
    FakeSocket.made.push(this)
  }
  open() {
    this.readyState = FakeSocket.OPEN
    this.onopen?.()
  }
  send(data: string) {
    this.sent.push(data)
  }
  close() {
    this.readyState = FakeSocket.CLOSED
  }
  /** Each time the session list was asked for: with changes, or without. */
  asked() {
    return this.sent.filter((m) => m.includes('"sessions"')).map((m) => (JSON.parse(m) as { changes: boolean }).changes)
  }
}

beforeEach(() => {
  vi.useFakeTimers()
  FakeSocket.made = []
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('{}', { status: 200 })),
  )
})
afterEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const session = (name: string) => ({ id: 'a', name }) as unknown as Session
const whole = (name: string, seq?: number) => JSON.stringify({ type: 'sessions', sessions: [session(name)], seq })
const changes = (base: number, seq: number, name: string) =>
  JSON.stringify({ type: 'sessions_changes', base, seq, changed: [session(name)], removed: [], order: null })

async function open() {
  useDaemonsStore.setState({ daemons: [] })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const { unmount } = renderHook(() => useDaemonStreams())
  await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(1))
  const ws = FakeSocket.made[0]!
  ws.open()
  await vi.waitFor(() => expect(ws.asked()).toEqual([true]))
  const comes = (data: string) => act(() => ws.onmessage?.({ data }))
  const shown = () => queryClient.getQueryData<Session[]>(daemonKey(id, 'sessions'))?.[0]?.name
  return { ws, comes, shown, unmount }
}

/** Time goes by on a connection that is alive. */
async function pass(ws: FakeSocket, ms: number) {
  for (let left = ms; left > 0; left -= 10_000) {
    act(() => ws.onmessage?.({ data: '{"type":"pong"}' }))
    await act(() => vi.advanceTimersByTimeAsync(Math.min(left, 10_000)))
  }
}
const [FIRST, SECOND, LAST] = WHOLE_LATE_MS as [number, number, number]

it('asks again for a whole list that came unreadable, and follows changes from the next', async () => {
  const { ws, comes, shown, unmount } = await open()
  comes(whole('first', 1))
  comes(changes(5, 6, 'wrong')) // does not fit: a whole one is asked for
  expect(ws.asked()).toEqual([true, true])
  comes(whole('cut off', 7).slice(0, -5))
  comes(changes(7, 8, 'wrong')) // these build on the one it could not read
  comes(changes(8, 9, 'wrong'))
  await pass(ws, FIRST - 1)
  expect(ws.asked()).toHaveLength(2)
  await pass(ws, 1)
  expect(ws.asked()).toEqual([true, true, true]) // once, whatever came meanwhile
  expect(shown()).toBe('first')
  comes(whole('read', 9))
  comes(changes(9, 10, 'followed'))
  expect(shown()).toBe('followed')
  await pass(ws, FIRST + SECOND + LAST) // it came: nothing more is asked for
  expect(ws.asked()).toHaveLength(3)
  unmount()
})

it('goes over to whole lists, and asks no more, when none it asks for can be read', async () => {
  const { ws, comes, shown, unmount } = await open()
  comes(whole('first', 1))
  comes(changes(5, 6, 'wrong'))
  await pass(ws, FIRST + SECOND)
  expect(ws.asked()).toEqual([true, true, true, true])
  await pass(ws, LAST)
  expect(ws.asked()).toEqual([true, true, true, true, false])
  await pass(ws, 5 * LAST)
  expect(ws.asked()).toHaveLength(5)
  expect(FakeSocket.made).toHaveLength(1)
  comes(whole('the next change'))
  expect(shown()).toBe('the next change')
  unmount()
})

it('takes a whole list that is only slow, asked for twice by then, for no fault of the changes', async () => {
  resetDiagnostics()
  const { ws, comes, shown, unmount } = await open()
  for (const seq of [10, 20]) {
    comes(whole('first', seq))
    comes(changes(5, 6, 'wrong'))
    await pass(ws, FIRST + 5_000)
    comes(whole('slow', seq + 1))
    comes(changes(seq + 1, seq + 2, 'followed'))
    expect(shown()).toBe('followed')
    comes(whole('asked for again', seq + 2)) // the answer to the second asking
    comes(changes(seq + 2, seq + 3, 'followed on'))
    expect(shown()).toBe('followed on')
  }
  await pass(ws, FIRST + SECOND + LAST)
  expect(ws.asked()).toEqual([true, true, true, true, true]) // with changes to the end
  expect(snapshot().sessionResyncs).toBe(2)
  unmount()
})

it('asks again for whole lists, not changes, once it has gone over to them', async () => {
  const { ws, comes, unmount } = await open()
  for (const seq of [10, 20, 30]) {
    comes(whole('first', seq))
    comes(changes(5, 6, 'wrong'))
  }
  expect(ws.asked()).toEqual([true, true, true, false])
  await pass(ws, FIRST)
  expect(ws.asked()).toEqual([true, true, true, false, false])
  comes(whole('read'))
  await pass(ws, FIRST + SECOND + LAST)
  expect(ws.asked()).toHaveLength(5)
  unmount()
})

it('waits no more once the socket is another or the stream stops', async () => {
  const { ws, comes, unmount } = await open()
  comes(whole('first', 1))
  comes(changes(5, 6, 'wrong'))
  ws.readyState = FakeSocket.CLOSED
  act(() => ws.onclose?.())
  await act(() => vi.advanceTimersByTimeAsync(1_000))
  await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(2))
  const next = FakeSocket.made[1]!
  next.open()
  await vi.waitFor(() => expect(next.asked()).toEqual([true]))
  await pass(next, FIRST + SECOND + LAST)
  expect(next.asked()).toEqual([true]) // its own asking alone
  act(() => next.onmessage?.({ data: whole('first', 1) }))
  act(() => next.onmessage?.({ data: changes(5, 6, 'wrong') }))
  expect(next.asked()).toHaveLength(2)
  next.close = () => {} // still open to the eye: a wait left behind would be seen
  act(() => useDaemonsStore.setState({ daemons: [] }))
  await act(() => vi.advanceTimersByTimeAsync(FIRST + SECOND + LAST))
  expect(next.asked()).toHaveLength(2)
  unmount()
})
