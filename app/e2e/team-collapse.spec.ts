// Team traffic folds into one row per run (`features/conversation/model/team.ts`): closed by default, the
// last reply under it, opened in place; a search into a closed group opens it and lands on its item once.
// MUXTOWER_SHOTS=<dir> also saves the lead's conversation at 390 px, light and dark, closed and one opened.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { DEMO } from './demo'

const SHOTS = process.env.MUXTOWER_SHOTS

test.setTimeout(90_000) // a cold dev server

async function lead(browser: Browser, colorScheme: 'light' | 'dark') {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, colorScheme, hasTouch: true })
  const page = await context.newPage()
  await page.goto(`${DEMO}#/d/demo/s/lead`)
  const pick = page.getByRole('radio', { name: 'Conversation' })
  await expect(pick).toBeVisible({ timeout: 30_000 })
  if ((await pick.getAttribute('aria-checked')) !== 'true') await pick.click()
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log).toBeVisible()
  return { context, page, log }
}

for (const colorScheme of ['light', 'dark'] as const) {
  test(`the lead's team traffic is folded, its last reply shown; one group opens in place (${colorScheme})`, async ({ browser }) => {
    const { context, page, log } = await lead(browser, colorScheme)
    const groups = log.locator('[data-team-group]')
    await expect(groups.first()).toBeVisible()
    await expect(groups.first()).toHaveAttribute('aria-expanded', 'false')
    // The owner's own words and the answers to them are never folded.
    await expect(log.getByText('Anything blocked?')).toBeVisible()
    await expect(log.getByText('Only the tax tests: they wait on the renderer rounding fix')).toBeVisible()
    const last = groups.last()
    // Watch events (muxtower's) and a trigger's delivery fold with the teammates' messages, in one run.
    await expect(last).toContainText('5 messages · muxtower, shop-api, nightly-deploy +1')
    await expect(log.getByText('Sent the PM the status')).toBeVisible() // the run's last reply, under it
    await expect(log.locator('[data-in-group]')).toHaveCount(0)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/team-collapsed-${colorScheme}.png` })

    const merged = groups.filter({ hasText: 'shop-api' }).filter({ hasText: 'review' })
    await merged.click()
    await expect(merged).toHaveAttribute('aria-expanded', 'true')
    await expect(log.locator('[data-team-prompt]').first()).toContainText('→')
    // Its card, open or closed, stays inside the column: nothing to scroll sideways.
    expect(await log.evaluate((l) => l.scrollWidth - l.clientWidth)).toBe(0)
    await merged.evaluate((el) => el.scrollIntoView({ block: 'start' }))
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/team-opened-${colorScheme}.png` })
    await merged.click() // the same row closes it
    await expect(log.locator('[data-in-group]')).toHaveCount(0)
    await context.close()
  })
}

// A group is a card (`groupCard`): on a wide window up to the reading width, not across the window, its chevron
// beside its words; opened, its rows are drawn inside the card's frame, the last reply below it, outside.
test('a group is a card at the reading width, its chevron by its words; opened, its rows inside it', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await page.goto(`${DEMO}#/d/demo/s/lead`)
  const pick = page.getByRole('radio', { name: 'Conversation' })
  await expect(pick).toBeVisible({ timeout: 30_000 })
  if ((await pick.getAttribute('aria-checked')) !== 'true') await pick.click()
  await page.getByRole('radio', { name: 'Session only', exact: true }).click()
  const log = page.getByRole('log', { name: 'Conversation' })
  const card = log.locator('[data-team-group]').last()
  await expect(card).toContainText('5 messages')
  await expect.poll(async () => (await log.boundingBox())!.width).toBeGreaterThan(1200) // the session alone, wide
  // The reading width, as the theme names it (`--width-reading`, in rem).
  const READING = await page.evaluate(() => {
    const root = getComputedStyle(document.documentElement)
    return parseFloat(root.getPropertyValue('--width-reading')) * parseFloat(root.fontSize)
  })
  expect(READING).toBeGreaterThan(0)
  const box = (await card.boundingBox())!
  expect(box.width).toBeLessThanOrEqual(READING + 0.5)
  const chevron = (await card.locator('svg').last().boundingBox())!
  const title = (await card.getByText(/^5 messages/).boundingBox())!
  expect(chevron.x + chevron.width).toBeLessThanOrEqual(box.x + box.width) // within the card
  expect(chevron.x - (title.x + title.width)).toBeLessThan(24) // beside the words, not at the window's edge

  await card.click()
  await expect(card).toHaveAttribute('aria-expanded', 'true')
  const rows = log.locator('[data-in-group]')
  await expect(rows.first()).toBeVisible()
  const top = (await card.boundingBox())!
  expect(top.width).toBeLessThanOrEqual(READING + 0.5)
  for (const row of await rows.all()) {
    if (!(await row.isVisible())) continue
    const r = (await row.locator('> div').boundingBox())!
    expect(r.x).toBeGreaterThanOrEqual(top.x - 0.5)
    expect(r.x + r.width).toBeLessThanOrEqual(top.x + top.width + 0.5)
  }
  // The run's last reply stays outside the card.
  const reply = log.getByText('Sent the PM the status')
  await reply.scrollIntoViewIfNeeded()
  await expect(reply.locator('xpath=ancestor::*[@data-in-group]')).toHaveCount(0)
  await context.close()
})

async function long(page: Page) {
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto(`${DEMO}?long=400#/d/demo/s/plan-launch`)
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log.locator('[data-seq="400"]')).toBeVisible({ timeout: 30_000 })
  return log
}

test('a search into a closed group far up opens it, lands on the item once, outlined', async ({ page }) => {
  const log = await long(page)
  await expect(log.locator('[data-in-group]')).toHaveCount(0)
  await page.keyboard.press('Control+KeyK')
  await page.getByRole('combobox').fill('Japanese price table')
  const hit = page.getByRole('option', { name: /Japanese price table/ }).first()
  await expect(hit).toBeVisible({ timeout: 10_000 })
  // Each frame from the click on, in the page: where the teammate's message is, and whether it is outlined.
  await page.evaluate(() => {
    const seen = { tops: [] as number[], outlined: false, inGroup: false }
    Object.assign(window, { found: seen })
    const frame = () => {
      const row = [...document.querySelectorAll<HTMLElement>('[role="log"] [data-seq]')].find((r) =>
        r.textContent?.includes('Proof-read the Japanese price table'),
      )
      const box = row?.getBoundingClientRect()
      if (row && box && box.bottom > 0 && box.top < innerHeight) {
        if (!seen.tops.length) {
          seen.outlined = !!row.querySelector('[class*="ring-accent"]')
          seen.inGroup = !!row.closest('[data-in-group]')
        }
        seen.tops.push(Math.round(box.top))
      }
      if (seen.tops.length < 20) requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  })
  await hit.click()
  const found = log.locator('[data-seq]').filter({ hasText: 'Proof-read the Japanese price table' }).first()
  await expect(found).toBeInViewport()
  const seen = () => page.evaluate(() => (window as unknown as { found: { tops: number[]; outlined: boolean; inGroup: boolean } }).found)
  await expect.poll(async () => (await seen()).tops.length).toBe(20)
  const { tops, outlined, inGroup } = await seen()
  expect(inGroup).toBe(true) // its group opened for it
  expect(outlined).toBe(true)
  expect(new Set(tops).size).toBe(1) // landed once: never moved
  // Its group's row says it is open, and closes it again.
  const header = log.locator('[data-team-group][aria-expanded="true"]').first()
  await expect(header).toBeVisible()
})
