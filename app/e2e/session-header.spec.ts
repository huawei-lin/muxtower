// The session header on its grid (components/ui/header-grid.tsx), on the demo's made-up hub: the lead zone
// (only the panel-left, ruled for the header's full height) while the layout hides the list, none while it
// shows; one left edge for the title's two lines; the attention badge on the button's corner; a phone's
// header with a back chevron, the state first in the meta line and nothing wider than the screen.
import { expect, test, type Browser, type Page } from '@playwright/test'

const DEMO = process.env.MUXTOWER_E2E_DEMO ?? 'http://127.0.0.1:4418/'

async function start(browser: Browser, width: number, height: number, touch = false) {
  const page = await (await browser.newContext({ viewport: { width, height }, hasTouch: touch })).newPage()
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
  return page
}

const header = (page: Page) => page.locator('header[data-component="session header"]')
const zone = (page: Page) => header(page).locator('[data-component="lead zone"]')
const box = async (l: ReturnType<Page['locator']>) => (await l.boundingBox())!

test('desktop 1280, session only: the panel-left alone in a ruled lead zone, the title lines on one edge', async ({ browser }) => {
  const page = await start(browser, 1280, 800)
  await page.getByRole('radio', { name: 'Session only', exact: true }).click()
  await expect(zone(page)).toBeVisible()
  const [h, z] = [await box(header(page)), await box(zone(page))]
  expect(Math.round(z.width)).toBe(52)
  expect(Math.round(z.height)).toBe(Math.round(h.height - 1)) // the header's full height, its bottom rule aside
  await expect(zone(page)).toHaveCSS('border-right-width', '1px')
  await expect(zone(page).getByRole('button')).toHaveCount(1)
  const toggle = zone(page).getByRole('button', { name: /^Show sessions/ })
  await expect(toggle).toBeVisible()
  // The count on the button's top-right corner, ringed: its own, not the title's.
  const badge = toggle.locator('[data-component="attention badge"]')
  const name = await toggle.getAttribute('aria-label')
  const needs = /\((\d+) needs? you\)/.exec(name ?? '')?.[1]
  if (needs) {
    await expect(badge).toHaveText(needs)
    const [b, t] = [await box(badge), await box(toggle)]
    expect(b.x + b.width).toBeLessThanOrEqual(t.x + t.width + 1)
    expect(b.y).toBeLessThanOrEqual(t.y + 1)
    expect(b.x).toBeGreaterThan(t.x + t.width / 2)
  }
  // One left edge: the name and the meta line, past the rule.
  const [title, meta] = [
    await box(header(page).getByRole('heading', { level: 1 })),
    await box(header(page).locator('[data-component="session meta"]')),
  ]
  expect(Math.round(title.x)).toBe(Math.round(meta.x))
  expect(title.x - (z.x + z.width)).toBeLessThanOrEqual(13)
  // The meta line is text parted by "·", the project after its hue's dot.
  await expect(header(page).locator('[data-component="session meta"] [data-separator]')).toHaveCount(2)
  await expect(header(page).locator('[data-tag="project"] > span[aria-hidden][data-hue]')).toHaveCount(1)
})

test('desktop 1280, the panes shown: no lead zone, the title at the header’s padding', async ({ browser }) => {
  const page = await start(browser, 1280, 800)
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toBeVisible()
  await expect(zone(page)).toHaveCount(0)
  const [h, title] = [await box(header(page)), await box(header(page).getByRole('heading', { level: 1 }))]
  expect(Math.round(title.x - h.x)).toBe(16)
})

test('phone 390: a back chevron in the zone, the state first in the meta line, read aloud out of the header, no overflow', async ({
  browser,
}) => {
  const page = await start(browser, 390, 844, true)
  const z = await box(zone(page))
  expect(Math.round(z.width)).toBe(48)
  const back = zone(page).getByRole('button', { name: /^Show sessions/ })
  const b = await box(back)
  expect(b.width).toBeGreaterThanOrEqual(40)
  expect(b.height).toBeGreaterThanOrEqual(40)
  // The state as a word at the meta line's start, not a badge beside the name.
  const meta = header(page).locator('[data-component="session meta"]')
  await expect(meta).toContainText(/^Has a question/)
  // The view switch and the menu fit; read aloud is not in the header.
  await expect(header(page).getByRole('button', { name: 'More actions' })).toBeInViewport({ ratio: 1 })
  await expect(header(page).getByRole('radiogroup', { name: 'Show' })).toBeInViewport({ ratio: 1 })
  await expect(header(page).getByRole('button', { name: /Read the last reply aloud|Stop reading/ })).toHaveCount(0)
  // Nothing wider than the screen: the page, the header, and the meta line (cut, never wrapped).
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  const h = await header(page).evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth }))
  expect(h.scroll).toBeLessThanOrEqual(h.client)
  expect((await box(meta)).height).toBeLessThan(30) // one line (the ⓘ, 24 px, sets its height)
  expect((await box(header(page))).x + (await box(header(page))).width).toBeLessThanOrEqual(390)
})
