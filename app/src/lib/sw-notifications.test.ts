import { describe, expect, it } from 'vitest'
import {
  alertsAgain,
  autoCloseMs,
  clearTags,
  isSessionTag,
  pushTag,
  pushUrl,
  quietText,
  sessionTag,
  staysOnScreen,
  type ClearOptions,
  type ShownNotification,
} from './sw-notifications'

interface Entry {
  title: string
  data?: unknown
  /** Listed by `getNotifications()` (Chromium's row). */
  listed: boolean
  /** Shown since the browser started: only then does `close()` take it off the screen. */
  live: boolean
}

/** Android's shade for one registration, as Chromium drives it: one entry per tag; a row the registration
 *  lists or not (an orphan: its row dropped, still on screen); `close()` on a row from before a restart does
 *  nothing but drop the row; showing under a tag replaces that tag's entry, whatever it was. */
class Shade {
  screen = new Map<string, Entry>()
  shows: string[] = []

  put(tag: string, entry: Partial<Entry> = {}) {
    this.screen.set(tag, { title: 'Has a question', listed: true, live: true, ...entry })
    return this
  }

  registration = {
    getNotifications: async (filter?: { tag?: string }): Promise<ShownNotification[]> =>
      [...this.screen]
        .filter(([tag, e]) => e.listed && (!filter?.tag || filter.tag === tag))
        .map(([tag, e]) => ({
          tag,
          data: e.data,
          close: () => {
            const now = this.screen.get(tag)
            if (now !== e) return
            if (e.live) this.screen.delete(tag)
            else e.listed = false // the row goes; the shade keeps it
          },
        })),
    showNotification: async (title: string, options?: NotificationOptions) => {
      this.shows.push(options!.tag!)
      this.screen.set(options!.tag!, { title, data: options!.data, listed: true, live: true })
    },
  }

  onScreen = () => [...this.screen].map(([tag, e]) => `${tag} ${e.title}`)
}

const notice: ClearOptions['notice'] = { ...quietText('build-box'), url: '/' }

describe('clearTags', () => {
  it('replaces, then closes, a notification the registration no longer lists (an orphan)', async () => {
    const shade = new Shade().put('d1:a', { listed: false }).put('d1:b')
    const outcome = await clearTags(shade.registration, ['d1:a'], { notice })
    expect(outcome).toMatchObject({ asked: ['d1:a'], present: [{ tag: 'd1:b', at: null }], replaced: ['d1:a'], closed: ['d1:a'], held: [] })
    expect(shade.onScreen()).toEqual(['d1:b Has a question'])
  })

  it('closes one listed from before a restart, which close() alone leaves on screen', async () => {
    const shade = new Shade().put('d1:a', { live: false }).put('d1:b')
    await clearTags(shade.registration, ['d1:a'], { notice })
    expect(shade.onScreen()).toEqual(['d1:b Has a question'])
  })

  it('a clearing push leaves the quiet notice, not the stale question, when nothing else would stay', async () => {
    const shade = new Shade().put('d1:a', { listed: false }).put('d1:b', { live: false })
    const outcome = await clearTags(shade.registration, ['d1:b', 'd1:a'], { notice, keepOne: true })
    expect(outcome).toMatchObject({ replaced: ['d1:b', 'd1:a'], closed: ['d1:a'], held: ['d1:b'] })
    expect(shade.onScreen()).toEqual([`d1:b ${notice.title}`])
    expect(notice.body).toBe('What you saw or answered on build-box was taken off this screen.')
    // Listed, so Chrome counts it: no notice of its own.
    expect((await shade.registration.getNotifications()).map((n) => n.tag)).toEqual(['d1:b'])
  })

  it('closes every replacement while another notification stays', async () => {
    const shade = new Shade().put('d1:a').put('d1:b').put('d1:c', { title: 'Finished' })
    expect(await clearTags(shade.registration, ['d1:a', 'd1:b'], { notice, keepOne: true })).toMatchObject({
      closed: ['d1:a', 'd1:b'],
      held: [],
    })
    expect(shade.onScreen()).toEqual(['d1:c Finished'])
  })

  it('a quiet notice from before stays as the one left, and goes once a real one stays', async () => {
    const shade = new Shade().put('d1:a', { title: notice.title, data: { quiet: true } }).put('d1:b')
    expect(await clearTags(shade.registration, ['d1:b'], { notice, keepOne: true })).toMatchObject({ closed: ['d1:b'], held: [] })
    expect(shade.onScreen()).toEqual([`d1:a ${notice.title}`])
    shade.put('d1:c', { title: 'Has a question' }) // a push shows one
    expect(await clearTags(shade.registration, [], { notice })).toMatchObject({ replaced: ['d1:a'], closed: ['d1:a'] })
    expect(shade.onScreen()).toEqual(['d1:c Has a question'])
  })

  it('shows nothing again for a tag known closed and no longer listed', async () => {
    const shade = new Shade().put('d1:b')
    const known = new Map([
      ['d1:a', { at: 1, shown: false }],
      ['d1:b', { at: 1, shown: false }],
    ])
    const outcome = await clearTags(shade.registration, ['d1:a', 'd1:b'], { notice, known })
    expect(outcome).toMatchObject({ replaced: ['d1:b'], closed: ['d1:b'] }) // listed: cleared all the same
    expect(shade.shows).toEqual(['d1:b'])
  })

  it('a clearing push with every tag known closed, and nothing listed, still leaves the quiet notice', async () => {
    const shade = new Shade()
    const known = new Map([
      ['d1:a', { at: 1, shown: false }],
      ['d1:b', { at: 1, shown: false }],
    ])
    const outcome = await clearTags(shade.registration, ['d1:a', 'd1:b'], { notice, known, keepOne: true })
    expect(outcome).toMatchObject({ replaced: ['d1:a'], closed: [], held: ['d1:a'] })
    expect(shade.onScreen()).toEqual([`d1:a ${notice.title}`])
    expect(await shade.registration.getNotifications()).toHaveLength(1) // Chrome counts it
  })

  it('an unlisted tag this device showed after the clear was sent is left alone', async () => {
    const shade = new Shade().put('d1:a', { listed: false }).put('d1:b', { listed: false }).put('d1:c')
    const known = new Map([
      ['d1:a', { at: 60_000, shown: true }], // shown after the clear (sent at 50 s)
      ['d1:b', { at: 40_000, shown: true }],
    ])
    const outcome = await clearTags(shade.registration, ['d1:a', 'd1:b'], { notice, known, sentAt: 50 })
    expect(outcome).toMatchObject({ replaced: ['d1:b'], closed: ['d1:b'] })
    expect(shade.onScreen()).toEqual(['d1:a Has a question', 'd1:c Has a question'])
  })

  it('keeps a notification the daemon sent after the clear', async () => {
    const shade = new Shade()
      .put('d1:a', { data: { sentAt: 60 } })
      .put('d1:b', { data: { sentAt: 40 } })
      .put('d1:c', { data: {} })
    const outcome = await clearTags(shade.registration, ['d1:a', 'd1:b', 'd1:c'], { notice, sentAt: 50 })
    expect(outcome.closed).toEqual(['d1:b', 'd1:c']) // one from before the time field goes too
    expect(shade.onScreen()).toEqual(['d1:a Has a question'])
  })

  it('the replacement is quiet, and says it is', async () => {
    const options: NotificationOptions[] = []
    const registration = {
      getNotifications: async () => [],
      showNotification: async (_t: string, o?: NotificationOptions) => void options.push(o!),
    }
    await clearTags(registration, ['d1:a'], { notice, sentAt: 7, now: 1000 })
    expect(options[0]).toMatchObject({ tag: 'd1:a', silent: true, renotify: false, data: { quiet: true, at: 1000, sentAt: 7, url: '/' } })
  })

  it('says what it was asked, what was listed and when it came, by tag only', async () => {
    const shown: ShownNotification[] = [
      { tag: 'd1:a', timestamp: 5, data: { at: 7, sentAt: 40 }, close: () => undefined },
      { tag: 'd1:b', timestamp: 9, close: () => undefined },
    ]
    const registration = { getNotifications: async () => shown, showNotification: async () => undefined }
    const outcome = await clearTags(registration, ['d1:a'], { notice })
    expect(outcome.present).toEqual([
      { tag: 'd1:a', at: 7, sentAt: 40 },
      { tag: 'd1:b', at: 9, sentAt: null },
    ])
  })
})

it('a replacement alerts again when the owner is needed or a turn finishes', () => {
  expect(alertsAgain('attention')).toBe(true)
  expect(alertsAgain('done')).toBe(true)
})

it("a trigger's push replaces its own last one, apart from other triggers and from sessions", () => {
  const deal = pushTag('d1', { kind: 'trigger', trigger: 'deal-watch' })
  expect(deal).toBe(pushTag('d1', { kind: 'trigger', trigger: 'deal-watch' }))
  expect(deal).not.toBe(pushTag('d1', { kind: 'trigger', trigger: 'build-alerts' }))
  expect(pushTag('d1', { session_id: 's1', kind: 'done' })).toBe(sessionTag('d1', 's1'))
  expect(pushTag('d1', { kind: 'recovery' })).toBe(sessionTag('d1', 'recovery'))
  expect(alertsAgain('trigger')).toBe(false)
})

it("a Todo push is one notification per item, replaced by the item's next, and a tap opens Todo on it", () => {
  const due = pushTag('d1', { kind: 'inbox', inbox_item: 12 })
  expect(due).toBe('d1:inbox:12')
  expect(pushTag('d1', { kind: 'inbox', inbox_item: 12 })).toBe(due) // "Handed: …" later replaces "Due: …"
  expect(pushTag('d1', { kind: 'inbox', inbox_item: 13 })).not.toBe(due)
  expect(pushTag('d2', { kind: 'inbox', inbox_item: 12 })).not.toBe(due)
  expect(alertsAgain('inbox')).toBe(true)
  expect(pushUrl('/app/', 'd1', { kind: 'inbox', inbox_item: 12 })).toBe('/app/inbox?item=12')
  expect(pushUrl('/', 'd1', { session_id: 's 1', kind: 'done' })).toBe('/d/d1/s/s%201')
  expect(pushUrl('/', 'd1', { kind: 'login' })).toBe('/')
})

it("a plan's limit is one notification per daemon, the newest replacing the last, and a tap opens Plan usage", () => {
  const limited = pushTag('d1', { kind: 'plan_usage' })
  expect(limited).toBe(sessionTag('d1', 'plan_usage'))
  expect(pushTag('d1', { kind: 'plan_usage' })).toBe(limited)
  expect(limited).not.toBe(pushTag('d1', { kind: 'login' }))
  expect(pushTag('d2', { kind: 'plan_usage' })).not.toBe(limited)
  expect(alertsAgain('plan_usage')).toBe(false) // informational rate-limit updates replace quietly
  expect(pushUrl('/app/', 'd1', { kind: 'plan_usage' })).toBe('/app/settings/notifications?focus=notifications.plan_usage')
})

it("each plan account's limit is its own notification, apart from the others and from an older daemon's one", () => {
  const work = pushTag('d1', { kind: 'plan_usage', plan_account: 'claude:k2' })
  expect(work).toBe('d1:plan_usage:claude:k2')
  expect(pushTag('d1', { kind: 'plan_usage', plan_account: 'claude:k2' })).toBe(work)
  expect(work).not.toBe(pushTag('d1', { kind: 'plan_usage', plan_account: 'claude:k1' }))
  expect(work).not.toBe(pushTag('d1', { kind: 'plan_usage' })) // an older daemon's: every account under one tag
  expect(isSessionTag(work)).toBe(false)
  expect(pushUrl('/', 'd1', { kind: 'plan_usage', plan_account: 'claude:k2' })).toBe(
    '/settings/notifications?focus=notifications.plan_usage',
  )
})

it("tells a session's tag from the daemon's own notices, which every push kind names", () => {
  for (const data of [
    { kind: 'login' as const },
    { kind: 'plan_usage' as const },
    { kind: 'recovery' as const },
    { kind: 'inbox' as const, inbox_item: 4 },
    { kind: 'trigger' as const, trigger: 'deal-watch' },
    {},
  ])
    expect(isSessionTag(pushTag('d1', data))).toBe(false)
  expect(isSessionTag(pushTag('d1', { session_id: 'build-box~5a6b', kind: 'attention' }))).toBe(true)
  expect(isSessionTag('no-colon')).toBe(false)
})

it("a session's failed fresh start: one notification per session, apart from its own, opening that session", () => {
  const data = { kind: 'fresh_start' as const, session_id: 'build-box~5a6b' }
  const failed = pushTag('d1', data)
  expect(failed).toBe('d1:fresh_start:build-box~5a6b') // the daemon's notice key, after its ref
  expect(failed).not.toBe(pushTag('d1', { kind: 'attention', session_id: 'build-box~5a6b' }))
  expect(isSessionTag(failed)).toBe(false)
  expect(pushUrl('/app/', 'd1', data)).toBe('/app/d/d1/s/build-box~5a6b')
})

it('a session that ended on its own: a notification of its own, apart from its alerts, opening the app', () => {
  const data = { kind: 'ended' as const, session_id: 'build-box~5a6b' }
  const ended = pushTag('d1', data)
  expect(ended).toBe('d1:ended:build-box~5a6b') // the daemon's notice key, after its ref
  expect(ended).not.toBe(pushTag('d1', { kind: 'attention', session_id: 'build-box~5a6b' }))
  expect(isSessionTag(ended)).toBe(false)
  expect(pushUrl('/app/', 'd1', data)).toBe('/app/') // it is no longer listed: its page would say so
})

it('a folder muxtower trusted for the owner: one notification per session, apart from its own, opening that session', () => {
  const data = { kind: 'team_trust' as const, session_id: 'build-box~5a6b' }
  const trusted = pushTag('d1', data)
  expect(trusted).toBe('d1:team_trust:build-box~5a6b') // the daemon's notice key, after its ref
  expect(trusted).not.toBe(pushTag('d1', { kind: 'attention', session_id: 'build-box~5a6b' }))
  expect(isSessionTag(trusted)).toBe(false)
  expect(pushUrl('/app/', 'd1', data)).toBe('/app/d/d1/s/build-box~5a6b')
})

it('a team task not delivered: one notification per receiver, apart from its own, opening that session', () => {
  const data = { kind: 'undelivered' as const, session_id: 'build-box~5a6b' }
  const tag = pushTag('d1', data)
  expect(tag).toBe('d1:undelivered:build-box~5a6b') // the daemon's notice key, after its ref
  expect(isSessionTag(tag)).toBe(false)
  expect(pushUrl('/app/', 'd1', data)).toBe('/app/d/d1/s/build-box~5a6b')
})

it("an agent's trigger waiting for approval: one notification per trigger, apart from its news and its session's, opening that session", () => {
  const data = { kind: 'trigger_approval' as const, trigger: 'acme-web-releases', session_id: 'build-box~5a6b' }
  const asks = pushTag('d1', data)
  expect(asks).toBe('d1:trigger_approval:acme-web-releases')
  expect(asks).not.toBe(pushTag('d1', { kind: 'trigger', trigger: 'acme-web-releases' }))
  expect(asks).not.toBe(pushTag('d1', { kind: 'attention', session_id: 'build-box~5a6b' })) // its prompt's stays apart
  expect(isSessionTag(asks)).toBe(false)
  expect(pushUrl('/app/', 'd1', data)).toBe('/app/d/d1/s/build-box~5a6b')
  expect(pushUrl('/app/', 'd1', { kind: 'trigger_approval', trigger: 'acme-web-releases' })).toBe('/app/') // nowhere in Todo
  expect(alertsAgain('trigger_approval')).toBe(true)
})

it('only actionable prompts stay pinned and re-alert; transient notices auto-close', () => {
  for (const blocking of ['attention', 'trigger_approval', 'inbox', 'login', 'recovery'] as const) {
    expect(staysOnScreen(blocking)).toBe(true)
    expect(autoCloseMs(blocking)).toBeNull()
  }
  expect(staysOnScreen('done')).toBe(false)
  expect(autoCloseMs('done')).toBe(8_000)
  for (const info of ['plan_usage', 'trigger', 'fresh_start', 'ended', 'undelivered', 'team_trust'] as const) {
    expect(staysOnScreen(info)).toBe(false)
    expect(autoCloseMs(info)).toBe(10_000)
    expect(alertsAgain(info)).toBe(false)
  }
  expect(alertsAgain('attention')).toBe(true)
  expect(alertsAgain('trigger_approval')).toBe(true)
  expect(alertsAgain('inbox')).toBe(true)
  expect(alertsAgain('done')).toBe(false)
})
