// Small text buttons (Send now, Resend, Retry: Button size="xs") keep their small look but are 40 px targets
// on a phone (`SMALL_HIT` in components/ui/button.tsx), and their hit boxes reach no other control. On the
// demo's made-up hub: `?queued=<id>` (a working session with its queue in use: Send now over the message box,
// and under a message sent meanwhile), `?fail=input` (a message that fails on its way: Retry).
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import { DEMO } from './demo'

async function start(browser: Browser, width: number, height: number, query: string) {
  const page = await (await browser.newContext({ viewport: { width, height }, hasTouch: width < 640 })).newPage()
  await page.goto(`${DEMO}${query}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
  return page
}

/** A message sent from the conversation view. */
async function sendInConversation(page: Page, text: string) {
  await page.getByRole('radio', { name: /^Conversation/ }).click()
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

test('phone 390: Send now over the message box is a 40 px target, over nothing else', async ({ browser }) => {
  const page = await start(browser, 390, 844, '?queued=web-app')
  const now = page.locator('[data-component="composer note"]').getByRole('button', { name: 'Send now' })
  await expect(now).toBeVisible()
  expect((await now.boundingBox())!.height).toBeLessThan(30) // still drawn small
  expect(await tapsAround(now)).toEqual(all)
  expect(await under(now)).toEqual([])
})

test('phone 390: Send now under a queued message is a 40 px target that does not reach the message', async ({ browser }) => {
  const page = await start(browser, 390, 844, '?queued=web-app')
  await sendInConversation(page, 'Also add a legend to the chart')
  const queued = page.locator('[data-outgoing="queued"]')
  const now = queued.getByRole('button', { name: 'Send now' })
  await expect(now).toBeVisible()
  expect(await tapsAround(now)).toEqual(all)
  expect(await under(now)).toEqual([])
})

test('phone 390: Retry on a message that failed is a 40 px target, clear of its Dismiss', async ({ browser }) => {
  const page = await start(browser, 390, 844, '?fail=input')
  await sendInConversation(page, 'Also add a legend to the chart')
  const retry = page.locator('[data-outgoing="failed"]').getByRole('button', { name: 'Retry' })
  await expect(retry).toBeVisible({ timeout: 15_000 })
  expect(await tapsAround(retry)).toEqual(all)
  expect(await under(retry)).toEqual([])
})

test('desktop 1280: Send now keeps its own size as its target', async ({ browser }) => {
  const page = await start(browser, 1280, 800, '?queued=web-app')
  const now = page.locator('[data-component="composer note"]').getByRole('button', { name: 'Send now' })
  await expect(now).toBeVisible()
  const around = await tapsAround(now)
  expect(around.up || around.down).toBe(false) // 19 px above or below a 24 px button: not it
})
