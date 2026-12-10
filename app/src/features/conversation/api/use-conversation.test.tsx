import { act, renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { setStreamStatus } from '@/lib/api/stream-status'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { useOutbox } from '@/lib/outbox'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { CHECK_MS, useConversation } from './use-conversation'

it('loads the latest items and stays idle when disabled', async () => {
  useDaemonsStore.setState({ daemons: [] })
  useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' })
  const id = useDaemonsStore.getState().daemons[0].id
  server.use(
    http.get('http://a.test/v1/sessions/cse_1/conversation', ({ request }) =>
      HttpResponse.json({
        session_id: 'cse_1',
        latest_seq: 32,
        items: [
          {
            seq: 16,
            kind: 'prompt',
            text: new URL(request.url).searchParams.get('limit'),
          },
          { seq: 32, kind: 'reply', text: 'done' },
        ],
      }),
    ),
  )
  const { result } = renderHook(() => useConversation(id, 'cse_1', true), {
    wrapper: wrapper(),
  })
  await waitFor(() => expect(result.current.data).toBeDefined())
  expect(result.current.data?.map((i) => [i.kind, i.text])).toEqual([
    ['prompt', '200'],
    ['reply', 'done'],
  ])

  const off = renderHook(() => useConversation(id, 'cse_2', false), {
    wrapper: wrapper(),
  })
  expect(off.result.current.fetchStatus).toBe('idle')
})

/** A hub whose conversation grows while the app's stream, open, carries none of it (a subscription sent on
 *  reconnecting that the hub, just restarted, could not take). */
function hub(id: string) {
  const items: ConversationItem[] = []
  const add = (n: number, text = 'reply') => {
    for (let i = 0; i < n; i++) items.push({ seq: (items.at(-1)?.seq ?? 0) + 16, kind: 'reply', text })
  }
  const asked: string[] = []
  const state = { unknown: false, thread: 'one' } // unknown: just restarted, it knows no session yet
  server.use(
    http.get('http://a.test/v1/sessions/cse_1/conversation', ({ request }) => {
      if (state.unknown) return HttpResponse.json({ detail: 'no such session' }, { status: 404 })
      const query = new URL(request.url).searchParams
      const after = Number(query.get('after') ?? 0)
      const limit = Number(query.get('limit') ?? 100)
      asked.push(`after=${after}&limit=${limit}`)
      const newer = items.filter((i) => i.seq > after)
      return HttpResponse.json({
        session_id: 'cse_1',
        latest_seq: items.at(-1)?.seq ?? 0,
        thread: state.thread,
        items: after === 0 ? newer.slice(-limit) : newer.slice(0, limit),
      })
    }),
  )
  setStreamStatus(id, 'open')
  return { items, add, asked, state }
}

function daemon() {
  useDaemonsStore.setState({ daemons: [] })
  useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' })
  return useDaemonsStore.getState().daemons[0].id
}

describe('an open conversation whose stream stopped carrying it', () => {
  it('catches up by itself when a turn ends, over a gap larger than any page it reads', async () => {
    const id = daemon()
    const h = hub(id)
    h.add(300)
    const { result, rerender } = renderHook(({ idle }) => useConversation(id, 'cse_1', true, idle), {
      wrapper: wrapper(),
      initialProps: { idle: false },
    })
    await waitFor(() => expect(result.current.data).toHaveLength(200))
    const before = result.current.data!
    h.add(1800) // the hub restarted; nothing came over the stream
    h.items.push({ seq: h.items.at(-1)!.seq + 16, kind: 'prompt', text: 'and deploy' })
    h.add(1, 'deployed')
    rerender({ idle: true }) // the turn ended (the sessions list still comes)
    await waitFor(() => expect(result.current.data?.at(-1)?.text).toBe('deployed'))
    const shown = result.current.data!
    // The latest 200, in a row as the hub has them: nothing from before the gap is left as if it joined.
    expect(shown.map((i) => i.seq)).toEqual(h.items.slice(-200).map((i) => i.seq))
    expect(shown.filter((i) => i.kind === 'prompt').map((i) => i.text)).toEqual(['and deploy'])
    expect(shown.map((i) => i.seq)).not.toContain(before.at(-1)!.seq)
  })

  it('checks on its own every so often, with nothing done', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const id = daemon()
      const h = hub(id)
      h.add(10)
      const { result } = renderHook(() => useConversation(id, 'cse_1', true, false), { wrapper: wrapper() })
      await waitFor(() => expect(result.current.data).toHaveLength(10))
      h.add(3, 'later')
      await vi.advanceTimersByTimeAsync(CHECK_MS)
      await waitFor(() => expect(result.current.data).toHaveLength(13))
      // Each check asks for one item past the newest shown; finding one, it reads the latest again.
      expect(h.asked).toContain(`after=${h.items[9]!.seq}&limit=1`)
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps what it shows, and asks no more, while it is up to date', async () => {
    const id = daemon()
    const h = hub(id)
    h.add(5)
    const { result, rerender } = renderHook(({ idle }) => useConversation(id, 'cse_1', true, idle), {
      wrapper: wrapper(),
      initialProps: { idle: false },
    })
    await waitFor(() => expect(result.current.data).toHaveLength(5))
    const shown = result.current.data
    const reads = h.asked.filter((a) => a.startsWith('after=0')).length
    rerender({ idle: true })
    await waitFor(() => expect(h.asked.at(-1)).toMatch(/limit=1$/))
    expect(h.asked.filter((a) => a.startsWith('after=0'))).toHaveLength(reads)
    expect(result.current.data).toBe(shown)
    // Only a turn's end checks at once: busy again asks nothing.
    const asked = h.asked.length
    rerender({ idle: false })
    await new Promise((r) => setTimeout(r, 50))
    expect(h.asked).toHaveLength(asked)
  })

  it('still checks after a read that failed while the hub restarted', async () => {
    const id = daemon()
    const h = hub(id)
    h.add(5)
    const { result, rerender } = renderHook(({ idle }) => useConversation(id, 'cse_1', true, idle), {
      wrapper: wrapper(),
      initialProps: { idle: false },
    })
    await waitFor(() => expect(result.current.data).toHaveLength(5))
    h.state.unknown = true
    await act(async () => void (await result.current.refetch())) // the stream opened again: read again, refused
    h.state.unknown = false
    h.add(2, 'after the restart')
    rerender({ idle: true })
    await waitFor(() => expect(result.current.data?.at(-1)?.text).toBe('after the restart'))
  })

  it('shows the conversation the agent started again (/clear) in place of all, its seqs starting again', async () => {
    const id = daemon()
    const h = hub(id)
    h.add(40, 'before')
    const { result, rerender } = renderHook(({ idle }) => useConversation(id, 'cse_1', true, idle), {
      wrapper: wrapper(),
      initialProps: { idle: false },
    })
    await waitFor(() => expect(result.current.data).toHaveLength(40))
    const { add, settle } = useOutbox.getState()
    for (const text of ['/clear', 'and the budget?']) settle(`${id}/cse_1`, add(`${id}/cse_1`, text, 640))
    h.items.splice(0, h.items.length, { seq: 32, kind: 'prompt', text: '/clear' }) // a new transcript
    h.state.thread = 'two'
    rerender({ idle: true })
    await waitFor(() => expect(result.current.data?.map((i) => i.text)).toEqual(['/clear']))
    expect(useOutbox.getState().sent[`${id}/cse_1`]?.map((m) => m.text)).toEqual(['and the budget?']) // /clear ran
  })
})
