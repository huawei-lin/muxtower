// Dragging the docked navigation sidebar and session list handles resizes them smoothly, keeps adjacent
// panes flush with no gap, persists across reloads, and resets on double-click.
import { expect, test, type Locator, type Page } from '@playwright/test'
import { DEMO } from './demo'

async function dragBy(page: Page, handle: Locator, dx: number) {
  const box = (await handle.boundingBox())!
  const startX = box.x + box.width / 2
  const startY = box.y + box.height / 2
  await page.mouse.move(startX, startY)
  await page.mouse.down()
  await page.mouse.move(startX + dx, startY, { steps: 6 })
  await page.mouse.up()
}

test('desktop 1440: drag sidebar and session list widths, persist across reload, double-click resets', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })

  const nav = page.getByRole('complementary', { name: 'Navigation' })
  const list = page.locator('section[aria-label="Sessions"]').first()
  const navHandle = page.getByRole('separator', { name: 'Resize navigation sidebar' })
  const listHandle = page.getByRole('separator', { name: 'Resize session list' })

  const initialNavWidth = Math.round((await nav.boundingBox())!.width)
  const initialListWidth = Math.round((await list.boundingBox())!.width)

  // Drag navigation sidebar wider by 80px and verify list stays flush right beside it.
  await dragBy(page, navHandle, 80)
  await expect.poll(async () => Math.round((await nav.boundingBox())!.width)).toBe(initialNavWidth + 80)
  const afterNav = (await nav.boundingBox())!
  const listAfterNav = (await list.boundingBox())!
  expect(Math.round(listAfterNav.x)).toBe(Math.round(afterNav.x + afterNav.width))

  // Drag session list narrower by 60px and verify persistence across reload.
  await dragBy(page, listHandle, -60)
  await expect.poll(async () => Math.round((await list.boundingBox())!.width)).toBe(initialListWidth - 60)

  await page.reload()
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
  expect(Math.round((await nav.boundingBox())!.width)).toBe(initialNavWidth + 80)
  expect(Math.round((await list.boundingBox())!.width)).toBe(initialListWidth - 60)

  // Double-clicking each handle resets back to the responsive default width.
  await navHandle.dblclick()
  await listHandle.dblclick()
  await expect.poll(async () => Math.round((await nav.boundingBox())!.width)).toBe(initialNavWidth)
  await expect.poll(async () => Math.round((await list.boundingBox())!.width)).toBe(initialListWidth)
})

test('phone 390: no resize handles shown when panes are not docked', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage()
  await page.goto(`${DEMO}#/`)
  await expect(page.locator('section[aria-label="Sessions"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('separator', { name: /^Resize / })).toHaveCount(0)
  const listWidth = Math.round((await page.locator('section[aria-label="Sessions"]').boundingBox())!.width)
  expect(listWidth).toBe(390)
})
