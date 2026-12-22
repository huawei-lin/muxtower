import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { IDLE_MS, PONG_TIMEOUT_MS } from './heartbeat'
import { DaemonStream } from './stream'
import { resetResume } from '../resume'

const noop = { onFrame: () => {}, onStatus: () => {}, onAuth: () => {} }

describe('stream auth order', () => {
  it('uses the cookie only when the app is served by the daemon itself', () => {
    const same = new DaemonStream({ id: 'a', name: 'a', url: 'https://d.example', token: 't' }, noop)
    expect(same.methods('https://d.example')).toEqual(['cookie', 'subprotocol', 'query'])
    expect(same.methods('https://app.example')).toEqual(['subprotocol', 'query'])
  })

  it('tries the method that worked last time first', () => {
    const stream = new DaemonStream({ id: 'a', name: 'a', url: 'https://d.example', token: 't', streamAuth: 'query' }, noop)
    expect(stream.methods('https://app.example')).toEqual(['query', 'subprotocol'])
  })
})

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
  drop() {
    this.close()
    this.onclose?.()
  }
}

describe('stream reconnects', () => {
  const daemon = { id: 'a', name: 'a', url: 'https://d.example', token: 't', streamAuth: 'subprotocol' as const }
  let statuses: string[]

  beforeEach(() => {
    vi.useFakeTimers()
    resetResume()
    FakeSocket.made = []
    statuses = []
    vi.stubGlobal('WebSocket', FakeSocket)
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{}', { status: 200 })),
    )
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  async function connected(handlers: Partial<ConstructorParameters<typeof DaemonStream>[1]> = {}) {
    const stream = new DaemonStream(daemon, { ...noop, onStatus: (s) => statuses.push(s), ...handlers })
    stream.start()
    await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(1))
    FakeSocket.made[0].open()
    await vi.waitFor(() => expect(statuses.at(-1)).toBe('open'))
    return stream
  }

  it('connects at once when the page is shown again, not at the end of the backoff', async () => {
    const stream = await connected()
    FakeSocket.made[0].drop() // the phone slept: the daemon closed it
    expect(statuses.at(-1)).toBe('offline')
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(2)) // no timer advanced
    FakeSocket.made[1].open()
    await vi.waitFor(() => expect(statuses.at(-1)).toBe('open'))
    await vi.advanceTimersByTimeAsync(1_000) // a later return, not the same one seen twice
    window.dispatchEvent(new Event('online')) // already open: it asks instead of connecting again
    expect(FakeSocket.made[1].sent.at(-1)).toBe('{"type":"ping"}')
    stream.stop()
  })

  it('connects at once when the page comes back from the back-forward cache or gets the focus', async () => {
    const stream = await connected()
    FakeSocket.made[0].drop()
    window.dispatchEvent(new Event('pageshow'))
    await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(2))
    stream.stop()
  })

  it('takes a connection that stops answering for dead and replaces it', async () => {
    const stream = await connected()
    const first = FakeSocket.made[0]
    await vi.advanceTimersByTimeAsync(IDLE_MS)
    expect(first.sent.at(-1)).toBe('{"type":"ping"}')
    first.onmessage?.({ data: '{"type":"pong"}' }) // answered: still alive
    await vi.advanceTimersByTimeAsync(PONG_TIMEOUT_MS)
    expect(FakeSocket.made).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(IDLE_MS + PONG_TIMEOUT_MS) // asked again, and nothing comes back
    await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(2))
    expect(first.readyState).toBe(FakeSocket.CLOSED)
    stream.stop()
  })

  it('keeps one subscription per session, sends each again on reconnecting, and again when asked', async () => {
    const stream = await connected()
    const a = { type: 'subscribe', topic: 'conversation', session_id: 'a', history: 0 } as const
    const b = { ...a, session_id: 'b' }
    const offA = stream.subscribe(a)
    stream.subscribe(b) // another session's: not taken for a's
    const sent = (ws: FakeSocket) =>
      ws.sent.filter((m) => m.includes('conversation')).map((m) => JSON.parse(m) as { type: string; session_id: string })
    expect(sent(FakeSocket.made[0]).map((m) => m.session_id)).toEqual(['a', 'b'])
    offA()
    expect(sent(FakeSocket.made[0]).at(-1)).toEqual({ ...a, type: 'unsubscribe' })
    FakeSocket.made[0].drop() // the daemon restarted
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(2))
    FakeSocket.made[1].open()
    await vi.waitFor(() => expect(statuses.at(-1)).toBe('open'))
    expect(sent(FakeSocket.made[1]).map((m) => m.session_id)).toEqual(['b'])
    stream.resubscribe(b) // the daemon could not take it: once more, as opening the view again would
    expect(sent(FakeSocket.made[1]).map((m) => m.session_id)).toEqual(['b', 'b'])
    stream.resubscribe(a) // no longer held: nothing
    expect(sent(FakeSocket.made[1])).toHaveLength(2)
    stream.stop()
  })

  it('asks in another way until the socket closes, then as it was asked for', async () => {
    const stream = await connected()
    const held = { type: 'subscribe', topic: 'sessions', history: 0, changes: true } as const
    const asked = (ws: FakeSocket) =>
      ws.sent.filter((m) => m.includes('sessions')).map((m) => (JSON.parse(m) as { changes: boolean }).changes)
    stream.insteadForNow({ ...held, changes: false }) // not held: nothing
    stream.subscribe(held)
    stream.resubscribe(held)
    stream.insteadForNow({ ...held, changes: false })
    stream.resubscribe(held) // asked again on the same socket: still the other way
    expect(asked(FakeSocket.made[0])).toEqual([true, true, false, false])
    FakeSocket.made[0].drop()
    stream.insteadForNow({ ...held, changes: false }) // no socket to last as long as
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.waitFor(() => expect(FakeSocket.made).toHaveLength(2))
    FakeSocket.made[1].open()
    await vi.waitFor(() => expect(statuses.at(-1)).toBe('open'))
    stream.resubscribe(held)
    expect(asked(FakeSocket.made[1])).toEqual([true, true])
    stream.stop()
  })

  it('says a subscription dropped only when its last holder lets go of it', async () => {
    const dropped: string[] = []
    const stream = await connected({ onUnsubscribe: (m) => dropped.push(`${m.topic}:${m.session_id}`) })
    const a = { type: 'subscribe', topic: 'conversation', session_id: 'a', history: 0 } as const
    const first = stream.subscribe(a)
    const second = stream.subscribe(a)
    first()
    expect(dropped).toEqual([])
    second()
    expect(dropped).toEqual(['conversation:a'])
    stream.stop()
  })
})
