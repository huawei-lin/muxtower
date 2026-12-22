import { act, renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { numberings, threads } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { useOlderItems } from './use-older-items'

const item = (seq: number): ConversationItem => ({ seq, kind: 'reply', text: `reply ${seq}` })
const range = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => item(from + i))
const seqs = (items: ConversationItem[] | undefined) => items?.map((i) => i.seq)

let id = ''
let asked: number[] = []
let answer: { numbering: string | null; page: number; fail: boolean }

beforeEach(() => {
  threads.clear()
  numberings.clear()
  useDaemonsStore.setState({ daemons: [] })
  useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' })
  id = useDaemonsStore.getState().daemons[0].id
  asked = []
  answer = { numbering: null, page: 3, fail: false }
  server.use(
    http.get('http://a.test/v1/sessions/cse_1/conversation', ({ request }) => {
      const before = Number(new URL(request.url).searchParams.get('before'))
      asked.push(before)
      if (answer.fail) return HttpResponse.json({ detail: 'no' }, { status: 500 })
      const items = range(1, before - 1).slice(-answer.page)
      return HttpResponse.json({ session_id: 'cse_1', latest_seq: 0, numbering: answer.numbering, items })
    }),
  )
})

const open = (latest: ConversationItem[]) =>
  renderHook(({ latest }) => useOlderItems(id, 'cse_1', latest), { wrapper: wrapper(), initialProps: { latest } })

it('reads back page by page to the start, then asks no more', async () => {
  const { result } = open(range(8, 10))
  expect(seqs(result.current.items)).toEqual([8, 9, 10])
  await act(() => result.current.load())
  expect(seqs(result.current.items)).toEqual([5, 6, 7, 8, 9, 10])
  await act(() => result.current.load())
  await act(() => result.current.load())
  expect(seqs(result.current.items)).toEqual(range(1, 10).map((i) => i.seq))
  await act(() => result.current.load()) // nothing before the first
  await act(() => result.current.load())
  expect(asked).toEqual([8, 5, 2, 1])
})

it('keeps what was read as the latest move on, and drops it across a gap', async () => {
  const { result, rerender } = open(range(8, 10))
  await act(() => result.current.load())
  rerender({ latest: range(9, 12) })
  expect(seqs(result.current.items)).toEqual(range(5, 12).map((i) => i.seq))
  rerender({ latest: range(11, 13) })
  expect(seqs(result.current.items)).toEqual(range(5, 13).map((i) => i.seq))
  rerender({ latest: range(40, 42) }) // more came at once than the latest hold
  expect(seqs(result.current.items)).toEqual([40, 41, 42])
})

it('drops what was read of a conversation the agent started again, or numbered anew', async () => {
  const { result, rerender } = open(range(8, 10))
  await act(() => result.current.load())
  numberings.set(`${id}/cse_1`, 'from-9000')
  rerender({ latest: range(8, 11) })
  expect(seqs(result.current.items)).toEqual([8, 9, 10, 11])
  await act(() => result.current.load()) // the read says another numbering than the one shown: not joined
  expect(seqs(result.current.items)).toEqual([8, 9, 10, 11])
})

it('leaves what is shown after a read that failed, and does not ask again at once', async () => {
  answer.fail = true
  const { result } = open(range(8, 10))
  await act(() => result.current.load())
  await act(() => result.current.load())
  await waitFor(() => expect(result.current.loading).toBe(false))
  expect(asked).toEqual([8])
  expect(seqs(result.current.items)).toEqual([8, 9, 10])
})

it('comes back with what was read when its page is opened again', async () => {
  const first = open(range(8, 10))
  await act(() => first.result.current.load())
  first.unmount()
  const again = open(range(9, 11))
  expect(seqs(again.result.current.items)).toEqual(range(5, 11).map((i) => i.seq))
})
