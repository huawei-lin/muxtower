import { refMedia } from '../model/gallery'
import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useRefreshFileMedia, useSessionMedia, useUnshownMedia } from './use-session-media'

it('fetches a file by its path as written and an inline image by item and place; tells which cannot show', async () => {
  const daemon = addDaemon()
  const asked: string[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/media`, ({ request }) => {
      const path = new URL(request.url).searchParams.get('path')!
      asked.push(path)
      return path === 'gone.png'
        ? HttpResponse.json({ detail: 'deleted since' }, { status: 410 })
        : new HttpResponse(new Uint8Array([1]), { headers: { 'content-type': 'image/png' } })
    }),
    http.get(`${DAEMON_URL}/v1/sessions/s1/items/:seq/media/:index`, ({ params }) => {
      asked.push(`${String(params.seq)}/${String(params.index)}`)
      return new HttpResponse(new Uint8Array([2]), { headers: { 'content-type': 'image/png' } })
    }),
  )
  const { result } = renderHook(
    () => ({
      file: useSessionMedia(daemon.id, 's1', { from: 'file', path: '~/a b.png' }),
      inline: useSessionMedia(daemon.id, 's1', { from: 'inline', seq: 7, index: 1 }),
      gone: useSessionMedia(daemon.id, 's1', { from: 'file', path: 'gone.png' }),
      none: useSessionMedia(daemon.id, 's1', undefined),
      unshown: useUnshownMedia(daemon.id, 's1'),
    }),
    { wrapper: wrapper() },
  )
  // By what they hold: fetch's Blob is Node's own class, not the page's (jsdom's).
  await waitFor(() => expect(result.current.file.data?.type).toBe('image/png'))
  await waitFor(() => expect(result.current.inline.data?.type).toBe('image/png'))
  expect([...new Uint8Array(await result.current.file.data!.arrayBuffer())]).toEqual([1])
  expect([...new Uint8Array(await result.current.inline.data!.arrayBuffer())]).toEqual([2])
  await waitFor(() => expect([...result.current.unshown]).toEqual(['file:gone.png']))
  expect(result.current.none.fetchStatus).toBe('idle')
  expect(asked.sort()).toEqual(['7/1', '~/a b.png', 'gone.png'].sort())
})

it('refreshes overwritten file images when a newer reply arrives while leaving videos and inline snapshots cached', async () => {
  const daemon = addDaemon()
  let version = 1
  let videoFetches = 0
  let inlineFetches = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/media`, ({ request }) => {
      const path = new URL(request.url).searchParams.get('path')
      if (path === 'clip.mp4') {
        videoFetches += 1
        return new HttpResponse(new Uint8Array([9]), { headers: { 'content-type': 'video/mp4' } })
      }
      return new HttpResponse(new Uint8Array([version]), { headers: { 'content-type': 'image/png' } })
    }),
    http.get(`${DAEMON_URL}/v1/sessions/s1/items/:seq/media/:index`, () => {
      inlineFetches += 1
      return new HttpResponse(new Uint8Array([7]), { headers: { 'content-type': 'image/png' } })
    }),
  )

  const initial: ConversationItem[] = [{ seq: 1, kind: 'reply', text: 'v1', media: [{ source: 'file', kind: 'image', path: 'plan.png' }] }]
  const { result, rerender } = renderHook(
    ({ items }: { items: ConversationItem[] }) => {
      useRefreshFileMedia(daemon.id, 's1', items)
      return {
        image: useSessionMedia(daemon.id, 's1', { from: 'file', path: 'plan.png' }),
        video: useSessionMedia(daemon.id, 's1', { from: 'file', path: 'clip.mp4' }),
        inline: useSessionMedia(daemon.id, 's1', { from: 'inline', seq: 1, index: 0 }),
      }
    },
    { wrapper: wrapper(), initialProps: { items: initial } },
  )

  await waitFor(() => expect(result.current.image.data?.size).toBe(1))
  await waitFor(() => expect(result.current.video.data?.size).toBe(1))
  await waitFor(() => expect(result.current.inline.data?.size).toBe(1))
  expect(new Uint8Array(await result.current.image.data!.arrayBuffer())[0]).toBe(1)

  // Agent overwrites plan.png on disk and sends a new reply
  version = 2
  const updated: ConversationItem[] = [
    ...initial,
    { seq: 2, kind: 'reply', text: 'v2 updated', media: [{ source: 'file', kind: 'image', path: 'plan.png' }] },
  ]
  rerender({ items: updated })

  await waitFor(async () => {
    const bytes = new Uint8Array(await result.current.image.data!.arrayBuffer())
    expect(bytes[0]).toBe(2)
  })
  expect(videoFetches).toBe(1)
  expect(inlineFetches).toBe(1)
})

it('keeps colliding inline images separate and never retries an identified image by ordinal', async () => {
  const daemon = addDaemon()
  const asked: string[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/items/1/media/0/identified/:id`, ({ params }) => {
      asked.push(String(params.id))
      return params.id === 'early' ? new HttpResponse(new Uint8Array([1])) : new HttpResponse(null, { status: 404 })
    }),
    http.get(`${DAEMON_URL}/v1/sessions/s1/items/1/media/0`, () => {
      asked.push('bare')
      return new HttpResponse(new Uint8Array([2]))
    }),
  )
  const image = (inline_id: string) => {
    const media = refMedia(1, { source: 'inline', kind: 'image', index: 0, inline_id })
    if (media?.from !== 'inline') throw new Error('missing reference')
    return media
  }
  const early = image('early')
  const tail = image('tail')
  const { result } = renderHook(
    () => ({
      early: useSessionMedia(daemon.id, 's1', early),
      tail: useSessionMedia(daemon.id, 's1', tail),
      hidden: useUnshownMedia(daemon.id, 's1'),
    }),
    { wrapper: wrapper() },
  )
  await waitFor(() => expect(result.current.early.data?.size).toBe(1))
  expect([...new Uint8Array(await result.current.early.data!.arrayBuffer())]).toEqual([1])
  await waitFor(() => expect([...result.current.hidden]).toEqual([tail.key]))
  expect(early.key).not.toBe(tail.key)
  expect(asked.sort()).toEqual(['early', 'tail'])
})
