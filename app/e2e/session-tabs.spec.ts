// Multi-tab session bar on desktop/tablet: replace on click, open in new tab via Ctrl/Meta+click,
// middle-click or row menu, drag-to-reorder, persistence across reloads, browser setting toggle, and hidden on phones.
import { expect, test, type Page } from '@playwright/test'
import { DEMO } from './demo'

const tabBar = (page: Page) => page.getByRole('navigation', { name: 'Open sessions' })
const tabIds = (page: Page) =>
  tabBar(page)
    .locator('[data-tab-id]')
    .evaluateAll((els) => els.map((el) => el.getAttribute('data-tab-id')))

test('desktop: single click replaces active tab; Ctrl+click, middle-click and menu open new tabs; persists, reorders, closes and toggles off', async ({
  browser,
}) => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } })
  const page = await ctx.newPage()
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
  // Only one session is open: tab bar stays hidden until 2+ tabs exist.
  await expect(tabBar(page)).toHaveCount(0)

  const rows = page.locator('[data-component="session list"] [data-row-link]')
  const second = rows.nth(1)
  const third = rows.nth(2)
  const fourth = rows.nth(3)
  await expect(fourth).toBeVisible()

  // Single click replaces the active tab in place (still only 1 tab, so tab bar remains hidden).
  await second.click()
  await expect(tabBar(page)).toHaveCount(0)

  // Switching to another folder/project in the sidebar and clicking a session still replaces the current tab (no extra tab opened).
  await page
    .getByRole('navigation', { name: 'Sessions' })
    .getByRole('link', { name: /^acme\/shop-api/ })
    .first()
    .click()
  await page.locator('[data-component="session list"] [data-row-link]').first().click()
  await expect(tabBar(page)).toHaveCount(0)
  await page
    .getByRole('navigation', { name: 'Sessions' })
    .getByRole('link', { name: /^All sessions/ })
    .click()
  await expect(fourth).toBeVisible()
  await second.click()
  await expect(tabBar(page)).toHaveCount(0)

  // Pin the single open tab in one click from the session header: the tab bar appears and the next single-click opens a new tab instead of replacing it.
  await page.getByRole('button', { name: 'Pin tab', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Unpin tab', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(tabBar(page)).toBeVisible()
  await expect.poll(() => tabIds(page)).toHaveLength(1)
  const [firstId] = await tabIds(page)

  // Single-clicking another session now opens it as a second tab alongside the pinned tab.
  await third.click()
  await expect.poll(() => tabIds(page)).toHaveLength(2)

  // Unpin the first tab directly from its pin button in the tab bar.
  const firstTabEl = tabBar(page).locator('[data-tab-id]').first()
  await firstTabEl.getByRole('button', { name: /^Unpin tab / }).click()
  await expect(firstTabEl.getByRole('button', { name: /^Pin tab / })).toHaveAttribute('aria-pressed', 'false')

  // Middle-click opens a third tab alongside them.
  await fourth.click({ button: 'middle' })
  await expect.poll(() => tabIds(page)).toHaveLength(3)

  // Row menu "Open in new tab" opens another tab (or focuses existing).
  await rows.first().click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Open in new tab' }).click()
  const beforeReload = await tabIds(page)
  expect(beforeReload.length).toBeGreaterThanOrEqual(3)
  expect(beforeReload).toContain(firstId)

  // Persisted to localStorage in order (note: the demo entry intentionally clears storage on page reload).
  const persisted = await page.evaluate(() => JSON.parse(localStorage.getItem('muxtower.session-tabs') ?? '{}'))
  expect(persisted.state?.enabled).toBe(true)
  expect(persisted.state?.tabs?.map((t: { key: string }) => t.key)).toEqual(beforeReload)

  // Drag the last (active, fully visible) tab left onto the previous tab to reorder.
  const count = beforeReload.length
  const dragTab = tabBar(page)
    .locator('[data-tab-id]')
    .nth(count - 1)
  const targetTab = tabBar(page)
    .locator('[data-tab-id]')
    .nth(count - 2)
  const aBox = (await dragTab.boundingBox())!
  const bBox = (await targetTab.boundingBox())!
  await page.mouse.move(aBox.x + aBox.width / 2, aBox.y + aBox.height / 2)
  await page.mouse.down()
  await page.mouse.move(aBox.x + aBox.width / 2 - 12, aBox.y + aBox.height / 2, { steps: 3 })
  await page.mouse.move(bBox.x + bBox.width / 4, bBox.y + bBox.height / 2, { steps: 10 })
  await page.mouse.up()
  await expect.poll(async () => (await tabIds(page))[count - 2]).toBe(beforeReload[count - 1])
  await expect(page.locator('.cursor-grabbing')).toHaveCount(0)

  // Close tabs down to 1: the tab bar hides once only a single tab remains.
  const countBeforeClose = (await tabIds(page)).length
  await tabBar(page)
    .locator('[data-tab-active="true"]')
    .getByRole('button', { name: /^Close / })
    .click()
  await expect.poll(async () => (await tabIds(page)).length).toBe(countBeforeClose - 1)
  while ((await tabBar(page).count()) > 0 && (await tabIds(page)).length > 1) {
    await tabBar(page)
      .locator('[data-tab-active="true"]')
      .getByRole('button', { name: /^Close / })
      .click()
    await expect.poll(async () => ((await tabBar(page).count()) ? (await tabIds(page)).length : 1)).toBeLessThan(countBeforeClose)
    if ((await tabBar(page).count()) === 0) break
  }
  await expect(tabBar(page)).toHaveCount(0)

  // Open a second tab again, then disable in Daemons › Session tabs (this browser).
  await third.click({ modifiers: ['Control'] })
  await expect(tabBar(page)).toBeVisible()
  await page.getByRole('link', { name: /Daemons/ }).click()
  const toggle = page.getByRole('checkbox', { name: 'Open sessions in tabs' })
  await expect(toggle).toBeChecked()
  await toggle.click()
  await expect(toggle).not.toBeChecked()

  await page.getByRole('link', { name: /^All/ }).click()
  await page.locator('[data-component="session list"] [data-row-link]').first().click()
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
  await expect(tabBar(page)).toHaveCount(0)

  await ctx.close()
})

test('phone: hides the session tab bar', async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true })
  const page = await ctx.newPage()
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
  await expect(tabBar(page)).toHaveCount(0)
  await ctx.close()
})

test('desktop: switching tabs preserves the reader’s scroll position in a long conversation and follows the end when left at the bottom', async ({
  browser,
}) => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const page = await ctx.newPage()
  await page.goto(`${DEMO}?long=400#/d/demo/s/plan-launch`)
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log.locator('[data-seq="400"]')).toBeVisible({ timeout: 30_000 })

  // Scroll up to the middle of the 400-item conversation and wait for VirtualRows to draw the rows there.
  await log.evaluate((el) => {
    el.scrollTop = Math.floor(el.scrollHeight * 0.4)
  })
  let readingSeq: string | null = null
  await expect
    .poll(async () => {
      readingSeq = await log.evaluate((el) => {
        const top = el.getBoundingClientRect().top
        const row = [...el.querySelectorAll<HTMLElement>('[data-seq]')].find((r) => r.getBoundingClientRect().bottom > top + 1)
        return row?.dataset.seq ?? null
      })
      return readingSeq ? Number(readingSeq) : 999
    })
    .toBeLessThan(350)
  await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeGreaterThan(500)

  // Open a second tab via Ctrl+click, then switch back to the first tab via the tab bar.
  const other = page.locator('[data-component="session list"] [data-row-link]').first()
  await other.click({ modifiers: ['Control'] })
  await expect(tabBar(page)).toBeVisible()
  await expect.poll(() => tabIds(page)).toHaveLength(2)

  await tabBar(page).locator('[data-tab-id="demo/plan-launch"] a').click()
  await expect(log.locator(`[data-seq="${readingSeq}"]`)).toBeInViewport({ timeout: 10_000 })
  expect(await log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeGreaterThan(500)
  await expect(page.getByRole('button', { name: 'New messages' })).toHaveCount(0)

  // Now scroll back to the bottom, switch to tab 2 and back: it stays at the bottom.
  await log.evaluate((el) => {
    el.scrollTop = el.scrollHeight
  })
  await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThanOrEqual(24)
  const secondTabId = (await tabIds(page))[1]!
  await tabBar(page).locator(`[data-tab-id="${secondTabId}"] a`).click()
  await tabBar(page).locator('[data-tab-id="demo/plan-launch"] a').click()
  await expect(log.locator('[data-seq="400"]')).toBeInViewport({ timeout: 10_000 })
  await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThanOrEqual(24)

  await ctx.close()
})
