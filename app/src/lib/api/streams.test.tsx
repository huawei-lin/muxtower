import { renderHook } from '@testing-library/react'
import { act } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { useOutbox } from '@/lib/outbox'
import { daemonKey, queryClient } from '@/lib/query'
import type { StreamStatus } from './stream-status'
import type { ServerFrame, StreamSubscribe } from './types'

type Handlers = {
  onStatus: (status: StreamStatus) => void
  onFrame: (frame: ServerFrame) => void
  onUnsubscribe: (message: StreamSubscribe) => void
}
const made: (Handlers & { resubscribed: StreamSubscribe[] })[] = []
vi.mock('./stream', () => ({
  DaemonStream: class {
    private readonly made: Handlers & { resubscribed: StreamSubscribe[] }
    constructor(_daemon: unknown, handlers: Handlers) {
      this.made = { ...handlers, resubscribed: [] }
      made.push(this.made)
    }
    subscribe() {
      return () => {}
    }
    resubscribe(message: StreamSubscribe) {
      this.made.resubscribed.push(message)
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
