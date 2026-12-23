import { expect, test, type CDPSession, type Page } from '@playwright/test'
import { openDemo } from './demo'

// A phone: the first tap after a swipe right on a session's row does what it is on. Through the browser's own touch
// input: what swallowed it was the browser (a tap that stops a fling makes no click), which jsdom knows nothing of.

type At = { x: number; y: number }
const touch = (cdp: CDPSession, type: 'touchStart' | 'touchMove' | 'touchEnd', touchPoints: At[]) =>
  cdp.send('Input.dispatchTouchEvent', { type, touchPoints })

/** A finger from `from`, `dx` across in a few quick moves, and let go still moving (a flick): paced as a finger's
 *  are, or the browser may take them for one move and starts no scroll of its own under it. */
async function flick(cdp: CDPSession, from: At, dx: number) {
  await touch(cdp, 'touchStart', [from])
  for (let i = 1; i <= 5; i++) {
    await touch(cdp, 'touchMove', [{ x: from.x + (dx * i) / 5, y: from.y + 2 }])
    await new Promise((next) => setTimeout(next, 8))
  }
  await touch(cdp, 'touchEnd', [])
}

async function tap(cdp: CDPSession, at: At) {
  await touch(cdp, 'touchStart', [at])
  await touch(cdp, 'touchEnd', [])
}

async function start(page: Page, path: string) {
  await openDemo(page, path)
  return page.context().newCDPSession(page)
}

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

test('a flick right on a row opens the sidebar, and the first tap there, at once, acts', async ({ page }) => {
  const cdp = await start(page, '#/')
  const row = (await page.locator('[data-swipe-row]').nth(1).boundingBox())!
  // Where Settings is once the sidebar is open: measured first, so the tap that counts waits for nothing.
  const sidebar = page.locator('[role="dialog"][aria-label="Navigation"]')
  const left = () => sidebar.evaluate((el) => Math.round(el.getBoundingClientRect().left))
  const from = { x: 80, y: row.y + row.height / 2 }
  await flick(cdp, from, 100)
  await expect.poll(left).toBe(0)
  const settings = (await page.getByRole('link', { name: 'Settings' }).boundingBox())!
  await page.keyboard.press('Escape')
  await expect(sidebar).toHaveAttribute('inert', '')
  await expect.poll(left).toBeLessThan(-200)

  await flick(cdp, from, 100)
  await expect.poll(left, { intervals: [20] }).toBe(0)
  await tap(cdp, { x: settings.x + settings.width / 2, y: settings.y + settings.height / 2 })
  await expect(page).toHaveURL(/#\/settings/)
})

test('a swipe right on the actions a row shows closes it, and the first tap on the row opens its session', async ({ page }) => {
  const cdp = await start(page, '#/')
  const row = page.locator('[data-swipe-row]').nth(1)
  const href = (await row.locator('[data-row-link]').getAttribute('href'))!
  const box = (await row.boundingBox())!
  const y = box.y + box.height * 0.3
  await flick(cdp, { x: 250, y }, -150)
  await expect(row).toHaveAttribute('data-swipe-open', 'true')
  const link = row.locator('[data-row-link]')
  await expect.poll(() => link.evaluate((el) => Math.round(el.getBoundingClientRect().right))).toBeLessThan(190) // slid all the way
  await flick(cdp, { x: 200, y }, 150) // from its actions: they cover most of it
  await expect(row).not.toHaveAttribute('data-swipe-open', 'true')
  await tap(cdp, { x: 200, y })
  await expect.poll(() => page.evaluate(() => location.hash)).toContain(href.slice(href.indexOf('#') + 1))
})
