import { describe, expect, it } from 'vitest'
import { alertsAgain, closeSessions, pushTag, pushUrl, sessionTag, type ShownNotification } from './sw-notifications'

function registration(...tags: string[]) {
  const closed: string[] = []
  const shown: ShownNotification[] = tags.map((tag) => ({ tag, close: () => closed.push(tag) }))
  return { closed, registration: { getNotifications: async () => shown.filter((n) => !closed.includes(n.tag)) } }
}

describe('closeSessions', () => {
  it("closes these sessions' notifications of that daemon only", async () => {
    const r = registration(sessionTag('d1', 'a'), sessionTag('d1', 'b'), sessionTag('d2', 'a'))
    expect((await closeSessions(r.registration, 'd1', ['a'])).closed).toEqual(['d1:a'])
    expect(r.closed).toEqual(['d1:a'])
  })
  it('a clearing push leaves one on screen: if closing would leave none, it closes none', async () => {
    const r = registration(sessionTag('d1', 'a'), sessionTag('d1', 'b'))
    expect(await closeSessions(r.registration, 'd1', ['a', 'b'], true)).toMatchObject({ closed: [], held: ['d1:a', 'd1:b'] })
    expect(r.closed).toEqual([])
    expect(await closeSessions(r.registration, 'd1', ['a'], true)).toMatchObject({ closed: ['d1:a'], held: [] })
    expect(r.closed).toEqual(['d1:a'])
    expect(await closeSessions(r.registration, 'd1', ['b'], true)).toMatchObject({ closed: [], held: ['d1:b'] }) // the last one stays
  })
  it('retries a held close alongside a visible push, even if the first close is skipped', async () => {
    let attempts = 0
    const shown: ShownNotification[] = [
      {
        tag: 'd1:b',
        data: { at: 100, sentAt: 1 },
        close: () => {
          if (++attempts === 2) shown.shift()
        },
      },
    ]
    const registration = { getNotifications: async () => [...shown] }
    expect((await closeSessions(registration, 'd1', ['b'], true, 2)).held).toEqual(['d1:b'])
    expect(attempts).toBe(0)
    expect((await closeSessions(registration, 'd1', ['b'], false, 3)).closed).toEqual(['d1:b'])
    expect((await closeSessions(registration, 'd1', ['b'], false, 4)).present).toEqual([{ tag: 'd1:b', at: 100 }])
    expect((await closeSessions(registration, 'd1', ['b'], false, 5)).present).toEqual([])
  })

  it('keeps a newer notification when an older settled push arrives late', async () => {
    const closed: string[] = []
    const shown = [
      { tag: 'd1:a', data: { at: 1000, sentAt: 40 }, close: () => closed.push('a') },
      { tag: 'd1:b', data: { at: 900, sentAt: 60 }, close: () => closed.push('b') },
      { tag: 'd1:c', data: { at: 1100 }, close: () => closed.push('c') },
    ]
    const registration = { getNotifications: async () => shown }
    // A legacy notification has no comparable daemon time and remains eligible for cleanup.
    await closeSessions(registration, 'd1', ['a', 'b', 'c'], true, 50)
    expect(closed).toEqual(['a', 'c'])
    // An old daemon still clears its listed sessions on the new worker.
    await closeSessions(registration, 'd1', ['b'])
    expect(closed).toEqual(['a', 'c', 'b'])
  })

  it('says what it was asked, what was there and when it came, by tag only', async () => {
    const shown: ShownNotification[] = [
      { tag: 'd1:a', timestamp: 5, data: { at: 7 }, close: () => undefined },
      { tag: 'd1:b', timestamp: 9, close: () => undefined },
    ]
    const outcome = await closeSessions({ getNotifications: async () => shown }, 'd1', ['a', 'gone'])
    expect(outcome).toEqual({
      asked: ['d1:a', 'd1:gone'],
      present: [
        { tag: 'd1:a', at: 7 },
        { tag: 'd1:b', at: 9 },
      ],
      closed: ['d1:a'],
      held: [],
    })
  })
})

it('a replacement alerts again only when the owner is needed', () => {
  expect(alertsAgain('attention')).toBe(true)
  expect(alertsAgain('done')).toBe(false)
})

it("a trigger's push replaces its own last one, apart from other triggers and from sessions", () => {
  const deal = pushTag('d1', { kind: 'trigger', trigger: 'deal-watch' })
  expect(deal).toBe(pushTag('d1', { kind: 'trigger', trigger: 'deal-watch' }))
  expect(deal).not.toBe(pushTag('d1', { kind: 'trigger', trigger: 'build-alerts' }))
  expect(pushTag('d1', { session_id: 's1', kind: 'done' })).toBe(sessionTag('d1', 's1'))
  expect(pushTag('d1', { kind: 'recovery' })).toBe(sessionTag('d1', 'recovery'))
  expect(alertsAgain('trigger')).toBe(true)
})

it("an Inbox push is one notification per item, replaced by the item's next, and a tap opens the Inbox on it", () => {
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
  expect(alertsAgain('plan_usage')).toBe(true) // a new limit alerts, even replacing the last one's notification
  expect(pushUrl('/app/', 'd1', { kind: 'plan_usage' })).toBe('/app/daemons#plan-usage')
})
