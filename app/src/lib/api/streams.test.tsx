import { renderHook } from '@testing-library/react'
import { act } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { useOutbox } from '@/lib/outbox'
import { daemonKey, queryClient } from '@/lib/query'
import type { StreamStatus } from './stream-status'
import type { ServerFrame, Session, StreamSubscribe } from './types'

type Handlers = {
  onStatus: (status: StreamStatus) => void
  onFrame: (frame: ServerFrame) => void
  onUnsubscribe: (message: StreamSubscribe) => void
}
const made: (Handlers & { resubscribed: StreamSubscribe[]; instead: StreamSubscribe[] })[] = []
vi.mock('./stream', () => ({
  DaemonStream: class {
    private readonly made: Handlers & { resubscribed: StreamSubscribe[]; instead: StreamSubscribe[] }
    constructor(_daemon: unknown, handlers: Handlers) {
      this.made = { ...handlers, resubscribed: [], instead: [] }
      made.push(this.made)
    }
    subscribe() {
      return () => {}
    }
    resubscribe(message: StreamSubscribe) {
      this.made.resubscribed.push(message)
    }
    insteadForNow(message: StreamSubscribe) {
      this.made.instead.push(message)
    }
    start() {}
    stop() {}
  },
}))

afterEach(() => vi.restoreAllMocks())

it('reads every shown conversation of a daemon again when its stream opens again, not when it first opens', async () => {
  const { useDaemonStreams } = await import('./streams')
  useDaemonsStore.setState({ daemons: [] })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const refetch = vi.spyOn(queryClient, 'refetchQueries').mockResolvedValue()
  const { unmount } = renderHook(() => useDaemonStreams())
  const { onStatus } = made.at(-1)!
  onStatus('connecting')
  onStatus('open')
  expect(refetch).not.toHaveBeenCalled()
  onStatus('offline') // the daemon restarted
  onStatus('connecting')
  onStatus('open')
  expect(refetch).toHaveBeenCalledTimes(1)
  expect(refetch).toHaveBeenCalledWith({ queryKey: daemonKey(id, 'conversation'), type: 'active' })
  unmount()
})

it('subscribes again, waiting longer each time, to a conversation the daemon could not read yet, until its items come', async () => {
  vi.useFakeTimers()
  try {
    const { useDaemonStreams, RESUBSCRIBE_MS } = await import('./streams')
    useDaemonsStore.setState({ daemons: [] })
    useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' })
    const { unmount } = renderHook(() => useDaemonStreams())
    const stream = made.at(-1)!
    const refusedFrame: ServerFrame = { type: 'error', message: 'no such session', topic: 'conversation', session_id: 's1' }
    act(() => stream.onFrame(refusedFrame))
    act(() => stream.onFrame({ type: 'error', message: 'bad message' })) // an older daemon's: names nothing
    await vi.advanceTimersByTimeAsync(RESUBSCRIBE_MS[0]! - 1)
    expect(stream.resubscribed).toEqual([])
    await vi.advanceTimersByTimeAsync(1)
    expect(stream.resubscribed).toEqual([{ type: 'subscribe', topic: 'conversation', session_id: 's1', history: 0 }])
    act(() => stream.onFrame(refusedFrame)) // refused again: a longer wait
    await vi.advanceTimersByTimeAsync(RESUBSCRIBE_MS[0]!)
    expect(stream.resubscribed).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(RESUBSCRIBE_MS[1]! - RESUBSCRIBE_MS[0]!)
    expect(stream.resubscribed).toHaveLength(2)
    act(() => stream.onFrame(refusedFrame))
    act(() => stream.onFrame({ type: 'conversation', session_id: 's1', items: [] })) // read at last: no more
    await vi.advanceTimersByTimeAsync(RESUBSCRIBE_MS.at(-1)!)
    expect(stream.resubscribed).toHaveLength(2)
    unmount()
  } finally {
    vi.useRealTimers()
  }
})

it('forgets a refused conversation once it is no longer subscribed: not sent again', async () => {
  vi.useFakeTimers()
  try {
    const { useDaemonStreams, RESUBSCRIBE_MS } = await import('./streams')
    useDaemonsStore.setState({ daemons: [] })
    useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' })
    const { unmount } = renderHook(() => useDaemonStreams())
    const stream = made.at(-1)!
    const message = { type: 'subscribe', topic: 'conversation', session_id: 's2', history: 0 } as const
    act(() => stream.onFrame({ type: 'error', message: 'no such session', topic: 'conversation', session_id: 's2' }))
    act(() => stream.onUnsubscribe(message)) // the session was left
    await vi.advanceTimersByTimeAsync(RESUBSCRIBE_MS.at(-1)!)
    expect(stream.resubscribed).toEqual([])
    // Refused again later (subscribed anew): from the first wait, not a longer one.
    act(() => stream.onFrame({ type: 'error', message: 'no such session', topic: 'conversation', session_id: 's2' }))
    await vi.advanceTimersByTimeAsync(RESUBSCRIBE_MS[0]!)
    expect(stream.resubscribed).toEqual([message])
    unmount()
  } finally {
    vi.useRealTimers()
  }
})

it('reads a conversation again, merging nothing, when its items start again (/clear: a new transcript)', async () => {
  const { useDaemonStreams } = await import('./streams')
  useDaemonsStore.setState({ daemons: [] })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const refetch = vi.spyOn(queryClient, 'refetchQueries').mockResolvedValue()
  const key = daemonKey(id, 'conversation', 's1')
  queryClient.setQueryData(key, [
    { seq: 16, kind: 'prompt', text: 'Plan the launch' },
    { seq: 9000, kind: 'reply', text: 'Here is the plan.' },
  ])
  const { unmount } = renderHook(() => useDaemonStreams())
  const { onFrame } = made.at(-1)!
  act(() => onFrame({ type: 'conversation', session_id: 's1', items: [{ seq: 9016, kind: 'prompt', text: 'and the budget?' }] }))
  expect(queryClient.getQueryData<unknown[]>(key)).toHaveLength(3)
  expect(refetch).not.toHaveBeenCalled()
  act(() => onFrame({ type: 'conversation', session_id: 's1', items: [{ seq: 32, kind: 'prompt', text: '/clear' }] }))
  expect(refetch).toHaveBeenCalledWith({ queryKey: key, exact: true })
  expect(queryClient.getQueryData<unknown[]>(key)).toHaveLength(3)
  unmount()
})

it('tells a conversation started again by its thread, when the frame and the one shown name one', async () => {
  const { useDaemonStreams } = await import('./streams')
  const { threads } = await import('./conversation')
  useDaemonsStore.setState({ daemons: [] })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const refetch = vi.spyOn(queryClient, 'refetchQueries').mockResolvedValue()
  const key = daemonKey(id, 'conversation', 's1')
  queryClient.setQueryData(key, [{ seq: 16, kind: 'prompt', text: 'Plan the launch' }])
  threads.set(`${id}/s1`, 'one')
  const { unmount } = renderHook(() => useDaemonStreams())
  const { onFrame } = made.at(-1)!
  act(() => onFrame({ type: 'conversation', session_id: 's1', thread: 'one', items: [{ seq: 32, kind: 'reply', text: 'ok' }] }))
  expect(queryClient.getQueryData<unknown[]>(key)).toHaveLength(2)
  const { add, settle } = useOutbox.getState()
  for (const text of ['/clear', 'and the budget?']) settle(`${id}/s1`, add(`${id}/s1`, text, 16))
  act(() => onFrame({ type: 'conversation', session_id: 's1', thread: 'two', items: [{ seq: 48, kind: 'prompt', text: '/clear' }] }))
  expect(refetch).toHaveBeenCalledWith({ queryKey: key, exact: true }) // newer seq, but another conversation
  expect(useOutbox.getState().sent[`${id}/s1`]?.map((m) => m.text)).toEqual(['and the budget?']) // /clear went in
  expect(queryClient.getQueryData<unknown[]>(key)).toHaveLength(2)
  unmount()
})

const session = (id: string, name = id) => ({ id, name }) as unknown as Session
const changed = (base: number, seq: number, ...sessions: Session[]): ServerFrame => ({
  type: 'sessions_changes',
  base,
  seq,
  changed: sessions,
  removed: [],
  order: null,
})

async function listing() {
  const { useDaemonStreams } = await import('./streams')
  useDaemonsStore.setState({ daemons: [] })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const { unmount } = renderHook(() => useDaemonStreams())
  const stream = made.at(-1)!
  const key = daemonKey(id, 'sessions')
  const names = () => queryClient.getQueryData<Session[]>(key)?.map((s) => s.name)
  return { stream, key, names, unmount }
}

it('builds the session list on what the stream brought, never on what the page read or changed itself', async () => {
  const { stream, key, names, unmount } = await listing()
  act(() => stream.onFrame({ type: 'sessions', sessions: [session('a'), session('b')], seq: 1 }))
  queryClient.setQueryData<Session[]>(key, (list) => list?.map((s) => (s.id === 'a' ? session('a', 'mine') : s))) // an edit shown early
  act(() => stream.onFrame(changed(1, 2, session('b', 'B'))))
  expect(names()).toEqual(['a', 'B'])
  queryClient.setQueryData(key, [session('b', 'as read before')]) // a slow answer to a request
  const read = queryClient.getQueryState(key)!.dataUpdatedAt
  await new Promise((done) => setTimeout(done, 5))
  act(() => stream.onFrame(changed(2, 3))) // nothing changed since: shown all the same
  expect(names()).toEqual(['a', 'B'])
  const shown = queryClient.getQueryState(key)!.dataUpdatedAt
  expect(shown).toBeGreaterThan(read)
  await new Promise((done) => setTimeout(done, 5))
  act(() => stream.onFrame(changed(3, 4)))
  expect(queryClient.getQueryState(key)!.dataUpdatedAt).toBeGreaterThan(shown) // when it came, an equal one too
  expect(stream.resubscribed).toEqual([])
  unmount()
})

it('asks for the whole session list when changes do not fit, and for no more changes when that goes on', async () => {
  const { resetDiagnostics, snapshot } = await import('@/lib/diagnostics')
  resetDiagnostics()
  const { stream, names, unmount } = await listing()
  const held = { type: 'subscribe', topic: 'sessions', history: 0, changes: true }
  for (const seq of [10, 20]) {
    act(() => stream.onFrame({ type: 'sessions', sessions: [session('a', `whole ${seq}`)], seq }))
    act(() => stream.onFrame(changed(seq + 5, seq + 6, session('a', 'wrong'))))
    act(() => stream.onFrame(changed(seq + 6, seq + 7, session('a', 'wrong')))) // on its way since: not asked for twice
    expect(names()).toEqual([`whole ${seq}`])
  }
  expect([stream.resubscribed, stream.instead]).toEqual([[held, held], []])
  act(() => stream.onFrame({ type: 'sessions', sessions: [session('a')], seq: 30 }))
  act(() => stream.onFrame(changed(35, 36)))
  expect(stream.resubscribed).toHaveLength(2)
  expect(stream.instead).toEqual([{ ...held, changes: false }])
  expect(snapshot().sessionResyncs).toBe(3)
  act(() => stream.onFrame({ type: 'sessions', sessions: [session('a', 'whole')] })) // whole ones, without a number
  expect(names()).toEqual(['whole'])
  unmount()
})

it('builds on no list from before the stream opened again', async () => {
  const { stream, names, unmount } = await listing()
  act(() => stream.onFrame({ type: 'sessions', sessions: [session('a')], seq: 1 }))
  act(() => stream.onStatus('offline'))
  act(() => stream.onStatus('open')) // perhaps another run of the daemon, with numbers of its own
  act(() => stream.onFrame(changed(1, 2, session('a', 'wrong'))))
  expect(names()).toEqual(['a'])
  expect(stream.resubscribed).toHaveLength(1)
  unmount()
})
