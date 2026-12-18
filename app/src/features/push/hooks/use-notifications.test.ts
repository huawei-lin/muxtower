import 'fake-indexeddb/auto'
import type { Session } from '@/lib/api/types'
import { renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { noteTags } from '@/lib/shown-tags'
import { DONE_CLOSE_GRACE_MS, useCloseSettledNotifications, useNotificationClicks, settledIn, settledTags } from './use-notifications'

const push = vi.fn()
const router = { history: { push } }
vi.mock('@tanstack/react-router', () => ({ useRouter: () => router }))
const posted = vi.hoisted(() => [] as { records: unknown[]; url?: string }[])
const kept = vi.hoisted(() => ({ records: [] as unknown[] }))
vi.mock('../api/report-clicks', async (actual) => ({
  ...(await actual<typeof import('../api/report-clicks')>()),
  postClicks: async (records: unknown[], url?: string) => void posted.push({ records, url }),
}))
vi.mock('@/lib/push-click-store', () => ({ takePushClicks: async () => kept.records.splice(0) }))

/** This browser as one that can push, its service worker's registration listing `shown`. A notification
 *  shown under a tag replaces the one there (`showNotification`); what is closed is said to `close`. */
function browser(shown: { tag: string; at: number; close: () => void }[]) {
  const container = new EventTarget() as ServiceWorkerContainer
  const list = shown.map((n) => ({ tag: n.tag, data: { at: n.at } as unknown, close: n.close }))
  const registration = {
    scope: 'https://app.example/push/nas/',
    getNotifications: async (filter?: { tag?: string }) =>
      list
        .filter((n) => !filter?.tag || n.tag === filter.tag)
        .map((n) => ({ ...n, close: () => (list.splice(list.indexOf(n), 1), n.close()) })),
    showNotification: async (_title: string, options: NotificationOptions) => {
      const at = list.findIndex((n) => n.tag === options.tag)
      const close = at >= 0 ? list[at]!.close : () => undefined
      if (at >= 0) list.splice(at, 1)
      list.push({ tag: options.tag!, data: options.data as unknown, close })
    },
  }
  container.getRegistrations = async () => [registration as unknown as ServiceWorkerRegistration]
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal('PushManager', class {})
  vi.stubGlobal('Notification', class {})
  Object.defineProperty(navigator, 'serviceWorker', { value: container, configurable: true })
  return container
}

afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(navigator, 'serviceWorker')
})

describe('useNotificationClicks', () => {
  const navigate = (data: unknown, port?: { postMessage: (m: unknown) => void }) => {
    const e = new MessageEvent('message', { data })
    Object.defineProperty(e, 'ports', { value: port ? [port] : [] })
    return e
  }

  it('goes where a notification tapped while the app is open points, and says so on its port', () => {
    const container = browser([])
    container.startMessages = vi.fn()
    renderHook(() => useNotificationClicks())
    expect(container.startMessages).toHaveBeenCalled() // the queue is not left shut until the page has loaded
    const port = { postMessage: vi.fn() }
    container.dispatchEvent(navigate({ type: 'navigate', url: '/d/nas/s/s2' }, port))
    container.dispatchEvent(navigate({ type: 'other' }))
    expect(push.mock.calls).toEqual([['/d/nas/s/s2']])
    expect(port.postMessage).toHaveBeenCalledWith({ type: 'navigated' })
    expect(push.mock.invocationCallOrder[0]).toBeLessThan(port.postMessage.mock.invocationCallOrder[0]!)
  })

  it('invokes the latest onNavigate callback before pushing history, without re-subscribing', () => {
    push.mockClear()
    const container = browser([])
    const addSpy = vi.spyOn(container, 'addEventListener')
    const first = vi.fn()
    const second = vi.fn()
    const { rerender } = renderHook(({ cb }: { cb: (url: string) => void }) => useNotificationClicks(cb), {
      initialProps: { cb: first },
    })
    rerender({ cb: second })
    expect(addSpy).toHaveBeenCalledTimes(1)

    const port = { postMessage: vi.fn() }
    container.dispatchEvent(navigate({ type: 'navigate', url: '/d/nas/s/s3' }, port))
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledWith('/d/nas/s/s3')
    expect(push).toHaveBeenCalledWith('/d/nas/s/s3')
    expect(second.mock.invocationCallOrder[0]).toBeLessThan(push.mock.invocationCallOrder[0]!)
    expect(push.mock.invocationCallOrder[0]).toBeLessThan(port.postMessage.mock.invocationCallOrder[0]!)
  })

  it("posts the worker's record with its own part, and the records kept from earlier clicks", async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    posted.length = 0
    kept.records.push({ id: 'old', stage: 'sw' })
    const container = browser([])
    renderHook(() => useNotificationClicks())
    await vi.waitFor(() => expect(posted).toEqual([{ records: [{ id: 'old', stage: 'sw' }], url: undefined }])) // at start
    const at = new Date(Date.now() - 120).toISOString()
    const click = {
      id: 'c1',
      at,
      stage: 'sw',
      base: '/',
      target: '/d/:daemon/s/:session',
      windows: [],
      others: [],
      chosen: 0,
      message: 'sent',
      ack: null,
      ackMs: null,
      focus: null,
      fallback: 'none',
      ms: 3,
    }
    container.dispatchEvent(navigate({ type: 'navigate', url: '/d/nas/s/s2', click }, { postMessage: () => {} }))
    expect(posted[1]).toEqual({
      records: [{ ...click, stage: 'app', app: { ms: 120, from: '/' } }],
      url: '/d/nas/s/s2',
    })
    kept.records.push({ id: 'c1', stage: 'sw', ack: true })
    await vi.advanceTimersByTimeAsync(3000) // the worker's whole record, by then kept
    expect(posted[2]?.records).toEqual([{ id: 'c1', stage: 'sw', ack: true }])
    vi.useRealTimers()
  })
})

describe('useCloseSettledNotifications', () => {
  it('closes the notifications of settled sessions, by news newer than them', async () => {
    const closed: string[] = []
    const note = (tag: string, at: number) => ({ tag, at, close: () => closed.push(tag) })
    browser([note('nas:read', 100), note('nas:waiting', 100), note('nas:stale', 300), note('nas:gone', 100)])
    const settled = (_daemon: string, session: string, since: number) =>
      session === 'gone' ? undefined : session === 'waiting' ? false : 200 >= since // the news is from 200
    renderHook(() => useCloseSettledNotifications(settled, 'v1'))
    await waitFor(() => expect(closed).toEqual(['nas:read']))
  })

  it('sweeps again when the installed app is resumed (pageshow), not only on start', async () => {
    const closed: string[] = []
    const shown = [{ tag: 'nas:a', at: 100, close: () => closed.push('nas:a') }]
    browser(shown)
    let settledNow = false
    renderHook(() => useCloseSettledNotifications(() => settledNow, 'v1'))
    await new Promise((r) => setTimeout(r, 350)) // the first sweep: nothing settled yet
    expect(closed).toEqual([])
    settledNow = true
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 60_000) // past the resume's de-duplication
    dispatchEvent(new PageTransitionEvent('pageshow'))
    await waitFor(() => expect(closed).toEqual(['nas:a']))
    vi.restoreAllMocks()
  })
})

describe('the app closes what Chromium forgot', () => {
  it('a tag this device showed and never closed, no longer listed, is cleared when its session is settled', async () => {
    const closed: string[] = []
    browser([{ tag: 'nas:listed', at: 100, close: () => closed.push('nas:listed') }])
    await noteTags('https://app.example/push/nas/', ['nas:orphan', 'nas:waiting'], true, 100)
    await noteTags('https://app.example/push/other/', ['nas:elsewhere'], true, 100)
    const settled = (_d: string, session: string) => session !== 'waiting'
    renderHook(() => useCloseSettledNotifications(settled, 'v2'))
    // The orphan was shown again under its tag (nothing was listed to close), then closed: gone from the list.
    await waitFor(() => expect(closed).toEqual(['nas:listed']))
    const registration = (await navigator.serviceWorker.getRegistrations())[0]!
    await waitFor(async () => expect((await registration.getNotifications()).map((n) => n.tag)).toEqual([]))
  })

  it("never picks the daemon's own notices: only the daemon says when their trouble is over", () => {
    const listed = ['nas:login', 'nas:plan_usage', 'nas:recovery', 'nas:inbox:4', 'nas:trigger:deal-watch', 'nas:news'].map((tag) => ({
      tag,
      data: { at: 100 },
      close: () => undefined,
    }))
    const ledger = [{ scope: 's', tag: 'nas:inbox:5', at: 50, shown: true }]
    expect(settledTags(listed, ledger, () => true)).toEqual([])
  })

  it('picks the settled, and any quiet notice the worker left', () => {
    const listed = [
      { tag: 'nas:a', data: { at: 100 }, close: () => undefined },
      { tag: 'nas:quiet', data: { at: 100, quiet: true }, close: () => undefined },
      { tag: 'nas:b', data: { at: 300 }, close: () => undefined },
    ]
    const ledger = [{ scope: 's', tag: 'nas:orphan', at: 50, shown: true }]
    const settled = (_d: string, _s: string, since: number) => since <= 200
    expect(settledTags(listed, ledger, settled)).toEqual(['nas:orphan', 'nas:a', 'nas:quiet'])
  })
  it('keeps a freshly shown done notification during its grace period, then closes it once expired', () => {
    const now = 100_000
    const listed = [
      { tag: 'nas:fresh-done', data: { at: now - 500, kind: 'done' }, close: () => undefined },
      { tag: 'nas:old-done', data: { at: now - DONE_CLOSE_GRACE_MS - 1, kind: 'done' }, close: () => undefined },
      { tag: 'nas:fresh-attention', data: { at: now - 500, kind: 'attention' }, close: () => undefined },
    ]
    expect(settledTags(listed, [], () => true, now)).toEqual(['nas:old-done', 'nas:fresh-attention'])
  })
})

describe('settledIn', () => {
  const settled = (s: Session) => !s.unread && !s.needs_attention
  const known = (sessions: Partial<Session>[], updatedAt = 2000) => ({ updatedAt, sessions: sessions as Session[] })

  it('a session seen and answered, archived, or gone from a newer list: its notification can go', () => {
    expect(settledIn(known([{ id: 'a', unread: false, needs_attention: false }]), 'a', 1000, settled)).toBe(true)
    expect(settledIn(known([{ id: 'a', unread: true, archived_at: '2026-11-13T00:00:00Z' }]), 'a', 1000, settled)).toBe(true)
    expect(settledIn(known([]), 'gone', 1000, settled)).toBe(true)
  })
  it('one still unread or waiting stays; a list older than the notification says nothing', () => {
    expect(settledIn(known([{ id: 'a', unread: true }]), 'a', 1000, settled)).toBe(false)
    expect(settledIn(known([], 500), 'gone', 1000, settled)).toBeUndefined()
    expect(settledIn(undefined, 'a', 1000, settled)).toBeUndefined()
  })
})
