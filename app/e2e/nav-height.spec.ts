// What a scrolling column holds keeps its height when there is more than fits: the column scrolls instead
// (tokens.css). On the demo's made-up hub.
import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

test('the Inbox row keeps its height when the sidebar scrolls', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 400 })
  await page.goto(`${DEMO}?sessions=60`)
  const sidebar = page.getByRole('complementary', { name: 'Navigation' })
  const inbox = sidebar.getByRole('link', { name: /^Inbox/ })
  await expect(inbox).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
  const column = inbox.locator('..')
  await expect.poll(() => column.evaluate((el) => el.scrollHeight - el.clientHeight)).toBeGreaterThan(0)
  expect((await inbox.boundingBox())!.height).toBe(36)
  expect((await sidebar.getByRole('link', { name: /^All sessions/ }).boundingBox())!.height).toBe(36)
})

test('the list options separator keeps its height when the menu scrolls', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 200 })
  await page.goto(DEMO)
  await page.getByRole('button', { name: 'List options' }).click()
  const menu = page.getByRole('menu')
  await expect.poll(() => menu.evaluate((el) => el.scrollHeight - el.clientHeight)).toBeGreaterThan(0)
  const separator = menu.getByRole('separator')
  await expect.poll(() => separator.evaluate((el) => el.getBoundingClientRect().height)).toBe(1)
})
