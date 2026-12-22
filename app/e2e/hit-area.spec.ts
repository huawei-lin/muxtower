// Small text buttons (Send now, Resend, Retry: Button size="xs") keep their small look but are 40 px targets
// for a finger, whatever the width (`SMALL_HIT` in components/ui/button.tsx), and their hit boxes reach no other control. On the
// demo's made-up hub: `?queued=<id>` (a working session with its queue in use: Send now in the composer's toolbar,
// and under a message sent meanwhile), `?fail=input` (a message that fails on its way: Retry).
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import { openDemo } from './demo'
import { messageBox } from './message-box'
import { settled } from './settled'

/** A context whose main pointer is a finger (`isMobile` with `hasTouch`: `pointer: coarse`) or a mouse. */
async function start(browser: Browser, width: number, touch: boolean, query = '', path = '/d/demo/s/web-app') {
  const page = await openDemo(browser, `${query}#${path}`, { viewport: { width, height: 844 }, hasTouch: touch, isMobile: touch })
  expect(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)).toBe(touch)
  // web-app waits on a question in the demo, unless it is working through its queue.
  if (path.startsWith('/d/')) await messageBox(page, { prompt: !query.includes('queued=web-app') })
  return page
}

/** A message sent from the conversation view. */
async function sendInConversation(page: Page, text: string) {
  await page.getByRole('radio', { name: /^Conversation/ }).click()
  const log = page.getByRole('log', { name: 'Conversation' })
  const views = page.getByRole('region', { name: 'Session views' })
  // The composer can send while the conversation is still sliding into the clipped pager.
  await expect
    .poll(async () => {
      const [conversation, pager] = await Promise.all([log.boundingBox(), views.boundingBox()])
      return conversation && pager ? Math.abs(conversation.x - pager.x) : Infinity
    })
    .toBeLessThan(0.5)
  await page.getByPlaceholder('Message the agent').fill(text)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
}

/** What a tap `dx`, `dy` from the button's centre lands on: the button itself, or what else. */
async function tapsAround(button: Locator) {
  return button.evaluate((el) => {
    const r = el.getBoundingClientRect()
    const [x, y] = [r.x + r.width / 2, r.y + r.height / 2]
    const lands = (dx: number, dy: number) => el.contains(document.elementFromPoint(x + dx, y + dy))
    // 19 px each way: inside a 40 px box centred on it (20 px is its edge).
    return { up: lands(0, -19), down: lands(0, 19), left: lands(-19, 0), right: lands(19, 0) }
  })
}

/** The other controls (or a message bubble) its 40 px hit box would cover. */
async function under(button: Locator) {
  return button.evaluate((el) => {
    const r = el.getBoundingClientRect()
    const [x, y, w] = [r.x + r.width / 2, r.y + r.height / 2, Math.max(r.width, 40)]
    const hit = { left: x - w / 2, right: x + w / 2, top: y - 20, bottom: y + 20 }
    return [...document.querySelectorAll('button, a[href], input, textarea, [role="button"], [data-outgoing] > div:first-child')]
      .filter((o) => o !== el && !o.contains(el) && !el.contains(o) && o.getClientRects().length)
      .filter((o) => {
        const q = o.getBoundingClientRect()
        return q.left < hit.right - 0.5 && q.right > hit.left + 0.5 && q.top < hit.bottom - 0.5 && q.bottom > hit.top + 0.5
      })
      .map((o) => o.getAttribute('aria-label') ?? o.textContent?.trim().slice(0, 30) ?? o.tagName)
  })
}

const all = { up: true, down: true, left: true, right: true }

/** Drawn small, yet a 40 px target over nothing else. */
async function expectTarget(button: Locator) {
  await expect(button).toBeVisible({ timeout: 15_000 })
  await settled(button.page())
  expect((await button.boundingBox())!.height).toBeLessThan(30)
  expect(await tapsAround(button)).toEqual(all)
  expect(await under(button)).toEqual([])
}

/** Send now in the composer's toolbar: a chip as tall as the toolbar's controls (40 px for a finger), not a small button. */
const inToolbar = (page: Page) => page.locator('[data-component="composer"]').getByRole('button', { name: /^Send now/ })

// A phone, and an unfolded foldable (the list and the session side by side): the pointer decides, not the width.
for (const width of [390, 880]) {
  test(`touch ${width}: Send now in the toolbar is a 40 px target, over nothing else`, async ({ browser }) => {
    const now = inToolbar(await start(browser, width, true, '?queued=web-app'))
    await expect(now).toBeVisible({ timeout: 15_000 })
    await settled(now.page()) // the chip its own size: not still coming in
    expect((await now.boundingBox())!.height).toBeCloseTo(40, 0)
    expect(await tapsAround(now)).toEqual(all)
  })

  test(`touch ${width}: Send now under a queued message does not reach the message`, async ({ browser }) => {
    const page = await start(browser, width, true, '?queued=web-app')
    await sendInConversation(page, 'Also add a legend to the chart')
    await expectTarget(page.locator('[data-outgoing="queued"]').getByRole('button', { name: 'Send now' }))
  })

  test(`touch ${width}: Retry on a message that failed is clear of its Dismiss`, async ({ browser }) => {
    const page = await start(browser, width, true, '?fail=input')
    await sendInConversation(page, 'Also add a legend to the chart')
    await expectTarget(page.locator('[data-outgoing="failed"]').getByRole('button', { name: 'Retry' }))
  })

  test(`touch ${width}: "how to update" is clear of what it opens`, async ({ browser }) => {
    const page = await start(browser, width, true, '', '/')
    // The demo's daemon is always current: here it has a newer release to mention.
    await page.evaluate(() => {
      const notice = {
        latest: '9.9.9',
        installed: '0.1.0',
        install: 'pip',
        commands: ['pip install -U muxtower'],
        important: { version: '0.2.0', reason: 'security' }, // the longest: it wraps on a phone, the link on its last line
        changes_url: 'https://example.com',
        installed_released_at: null,
        latest_released_at: null,
      }
      const real = window.fetch
      window.fetch = async (input, init) => {
        const request = new Request(input, init)
        const asked = request.method === 'GET' && new URL(request.url).pathname === '/v1/update'
        return asked ? Response.json({ enabled: true, notice }) : real(request)
      }
      location.hash = '#/settings/device'
    })
    const how = page.getByRole('button', { name: 'how to update' })
    await how.click({ timeout: 15_000 })
    await expectTarget(how)
    // Nor the panel it opens (12 px under a link).
    const [link, panel] = [(await how.boundingBox())!, (await page.getByText("On the daemon's machine:").locator('..').boundingBox())!]
    expect(panel.y).toBeGreaterThanOrEqual(link.y + link.height / 2 + 20 - 0.5)
  })
}

// With a mouse a small button's target is its own size, on a narrow window too.
for (const width of [1280, 390]) {
  test(`mouse ${width}: Send now in the toolbar is the toolbar's 34 px, its own size as its target`, async ({ browser }) => {
    const now = inToolbar(await start(browser, width, false, '?queued=web-app'))
    await expect(now).toBeVisible({ timeout: 15_000 })
    await settled(now.page()) // the chip its own size: not still coming in
    expect((await now.boundingBox())!.height).toBeCloseTo(34, 0)
    const around = await tapsAround(now)
    expect(around.up || around.down).toBe(false) // 19 px above or below a 34 px button: not it
  })
}
