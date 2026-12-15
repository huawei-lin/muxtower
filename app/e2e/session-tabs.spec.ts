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

  // Open a second tab again, then disable in Settings › Sessions › Open sessions in tabs.
  await third.click({ modifiers: ['Control'] })
  await expect(tabBar(page)).toBeVisible()
  await page.getByRole('link', { name: /^Settings/ }).click()
  await page.getByRole('link', { name: /^Sessions/ }).click()
  const toggle = page.getByRole('switch', { name: 'Open sessions in tabs' })
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')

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

test('desktop: many open tabs shrink to fit the bar instead of overflowing horizontally', async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } })
  const page = await ctx.newPage()
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })

  // Open 8 tabs via Ctrl+click across the session list (enough that fixed-width 208px tabs would overflow by >600px).
  const rows = page.locator('[data-component="session list"] [data-row-link]')
  const available = Math.min(8, await rows.count())
  expect(available).toBeGreaterThanOrEqual(7)
  for (let i = 0; i < available; i++) {
    await rows.nth(i).click({ modifiers: ['Control'] })
  }
  await expect(tabBar(page)).toBeVisible()
  await expect.poll(async () => (await tabIds(page)).length).toBeGreaterThanOrEqual(7)

  const metrics = await tabBar(page).evaluate((nav) => {
    const scroller = nav.querySelector<HTMLElement>('[data-scroll-row]')!
    const widths = [...nav.querySelectorAll<HTMLElement>('[data-tab-id]')].map((el) => Math.round(el.getBoundingClientRect().width))
    return {
      clientWidth: Math.round(scroller.clientWidth),
      scrollWidth: Math.round(scroller.scrollWidth),
      widths,
    }
  })

  // Every tab shrank cleanly below the 208px max width and fits with zero horizontal overflow.
  expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth + 1)
  expect(Math.max(...metrics.widths)).toBeLessThan(180)
  expect(Math.min(...metrics.widths)).toBeGreaterThanOrEqual(64)
  await expect(tabBar(page).getByRole('button', { name: 'Scroll left' })).toHaveCount(0)
  await expect(tabBar(page).getByRole('button', { name: 'Scroll right' })).toHaveCount(0)

  // Clicking the first shrunk tab still activates it cleanly without accidental close/pin.
  const firstId = (await tabIds(page))[0]!
  await tabBar(page).locator(`[data-tab-id="${firstId}"] a`).click()
  await expect(tabBar(page).locator(`[data-tab-id="${firstId}"]`)).toHaveAttribute('data-tab-active', 'true')

  await ctx.close()
})

async function topVisibleSeq(log: ReturnType<Page['getByRole']>) {
  return log.evaluate((el) => {
    const scrollerTop = el.getBoundingClientRect().top
    const row = [...el.querySelectorAll<HTMLElement>('[data-seq]')].find((r) => r.getBoundingClientRect().bottom > scrollerTop + 1)
    if (!row?.dataset.seq) return null
    return {
      seq: row.dataset.seq,
      relTop: Math.round(row.getBoundingClientRect().top - scrollerTop),
      scrollTop: Math.round(el.scrollTop),
    }
  })
}

for (const [label, itemCount] of [
  ['short (<40 items)', 35],
  ['long (400 items)', 400],
] as const) {
  test(`desktop: switching tabs preserves exact pixel scroll position in a ${label} conversation and follows the end when left at the bottom`, async ({
    browser,
  }) => {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } })
    const page = await ctx.newPage()
    await page.goto(`${DEMO}?long=${itemCount}#/d/demo/s/plan-launch`)
    const log = page.getByRole('log', { name: 'Conversation' })
    await expect(log.locator(`[data-seq="${itemCount}"]`)).toBeVisible({ timeout: 30_000 })

    // Scroll partway up (mid-item offset too) and let the layout settle.
    await log.evaluate((el) => {
      el.scrollTop = Math.floor((el.scrollHeight - el.clientHeight) * 0.43) + 17
    })
    await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeGreaterThan(250)
    // Wait a couple frames so VirtualRows finishes any measurement corrections at the scroll position.
    await page.waitForTimeout(250)
    const before = await topVisibleSeq(log)
    expect(before).not.toBeNull()
    expect(Number(before!.seq)).toBeLessThan(itemCount)

    // Open a second tab via Ctrl+click, then switch back to the first tab via the tab bar.
    const other = page.locator('[data-component="session list"] [data-row-link]').first()
    await other.click({ modifiers: ['Control'] })
    await expect(tabBar(page)).toBeVisible()
    await expect.poll(() => tabIds(page)).toHaveLength(2)
    await expect(page.getByPlaceholder('Message the agent')).toBeVisible()

    const secondTabId = (await tabIds(page))[1]!
    await tabBar(page).locator('[data-tab-id="demo/plan-launch"] a').click()
    await expect(log.locator(`[data-seq="${before!.seq}"]`)).toBeInViewport({ timeout: 10_000 })
    // Wait past idle overscan expansion to verify the view never drifts after landing.
    await page.waitForTimeout(400)
    const afterFirst = await log.evaluate((el, seq) => {
      const scrollerTop = el.getBoundingClientRect().top
      const row = el.querySelector<HTMLElement>(`[data-seq="${seq}"]`)
      return row ? Math.round(row.getBoundingClientRect().top - scrollerTop) : null
    }, before!.seq)
    expect(afterFirst).not.toBeNull()
    expect(Math.abs(afterFirst! - before!.relTop)).toBeLessThanOrEqual(2)
    await expect(page.getByRole('button', { name: 'New messages' })).toHaveCount(0)

    // Switch away and back a second time without scrolling: exact position must still hold.
    await tabBar(page).locator(`[data-tab-id="${secondTabId}"] a`).click()
    await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
    await tabBar(page).locator('[data-tab-id="demo/plan-launch"] a').click()
    await expect(log.locator(`[data-seq="${before!.seq}"]`)).toBeInViewport({ timeout: 10_000 })
    await page.waitForTimeout(400)
    const afterSecond = await log.evaluate((el, seq) => {
      const scrollerTop = el.getBoundingClientRect().top
      const row = el.querySelector<HTMLElement>(`[data-seq="${seq}"]`)
      return row ? Math.round(row.getBoundingClientRect().top - scrollerTop) : null
    }, before!.seq)
    expect(afterSecond).not.toBeNull()
    expect(Math.abs(afterSecond! - before!.relTop)).toBeLessThanOrEqual(2)

    // Now scroll back to the bottom, switch to tab 2 and back: it stays at the bottom.
    await log.evaluate((el) => {
      el.scrollTop = el.scrollHeight
    })
    await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThanOrEqual(24)
    await tabBar(page).locator(`[data-tab-id="${secondTabId}"] a`).click()
    await tabBar(page).locator('[data-tab-id="demo/plan-launch"] a').click()
    await expect(log.locator(`[data-seq="${itemCount}"]`)).toBeInViewport({ timeout: 10_000 })
    await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThanOrEqual(24)

    await ctx.close()
  })
}
