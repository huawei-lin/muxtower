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

test('desktop 1440: drag sidebar and session list widths, persist to storage, double-click resets', async ({ page }) => {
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

  // Drag session list narrower by 60px and verify both widths are persisted to localStorage (demo mode
  // intentionally clears storage on page reload via demo/reset.ts, while unit tests verify rehydration).
  await dragBy(page, listHandle, -60)
  await expect.poll(async () => Math.round((await list.boundingBox())!.width)).toBe(initialListWidth - 60)

  const persisted = await page.evaluate(() => JSON.parse(localStorage.getItem('muxtower.layout') ?? '{}'))
  expect(persisted.state?.sidebarWidth).toBe(initialNavWidth + 80)
  expect(persisted.state?.listWidth).toBe(initialListWidth - 60)

  // Double-clicking each handle resets back to the responsive default width.
  await navHandle.dblclick()
  await listHandle.dblclick()
  await expect.poll(async () => Math.round((await nav.boundingBox())!.width)).toBe(initialNavWidth)
  await expect.poll(async () => Math.round((await list.boundingBox())!.width)).toBe(initialListWidth)
})

test('desktop 1440: narrowing the 2-pane session list folds overflow icons into the menu without overflowing', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })

  // Switch to 2-pane (list and session) mode so the list header holds the switch, Show sidebar, Inbox, Daemons, options, and New session.
  await page.getByRole('radio', { name: 'List and session', exact: true }).click()
  const list = page.locator('section[aria-label="Sessions"]').first()
  const header = list.locator('header').first()
  const listHandle = page.getByRole('separator', { name: 'Resize session list' })

  // At default 384px, Inbox and Daemons links and the layout switch sit directly in the header.
  await expect(header.getByRole('link', { name: /^Inbox/ })).toBeVisible()
  await expect(header.getByRole('link', { name: /^Daemons/ })).toBeVisible()
  await expect(header.getByRole('radiogroup', { name: 'Layout' })).toBeVisible()

  // Drag narrower to ~300px: Inbox and Daemons fold into the menu (carrying the Inbox badge), switch stays, nothing overflows.
  await dragBy(page, listHandle, -84)
  await expect(header.getByRole('link', { name: /^Inbox/ })).toHaveCount(0)
  await expect(header.getByRole('link', { name: /^Daemons/ })).toHaveCount(0)
  await expect(header.getByRole('radiogroup', { name: 'Layout' })).toBeVisible()
  const moreAt300 = header.getByRole('button', { name: /^List options/ })
  await expect(moreAt300.locator('[data-component="corner mark"]')).toBeVisible()
  const paneAt300 = (await list.boundingBox())!
  const addAt300 = (await header.getByRole('button', { name: 'New session' }).boundingBox())!
  expect(addAt300.x + addAt300.width).toBeLessThanOrEqual(paneAt300.x + paneAt300.width + 1)

  // Drag all the way down to the minimum width (240px): the layout switch also folds into the menu so the title stays readable and nothing overflows.
  await dragBy(page, listHandle, -120)
  await expect.poll(async () => Math.round((await list.boundingBox())!.width)).toBe(240)
  await expect(header.getByRole('radiogroup', { name: 'Layout' })).toHaveCount(0)
  const paneAt240 = (await list.boundingBox())!
  const addAt240 = (await header.getByRole('button', { name: 'New session' }).boundingBox())!
  const headingAt240 = (await header.getByRole('heading', { level: 1 }).boundingBox())!
  expect(addAt240.x + addAt240.width).toBeLessThanOrEqual(paneAt240.x + paneAt240.width + 1)
  expect(headingAt240.width).toBeGreaterThanOrEqual(20)
  expect(await header.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)

  // Opening the menu exposes folded Inbox, Daemons, and Layout options.
  await header.getByRole('button', { name: /^List options/ }).click()
  await expect(page.getByRole('menuitem', { name: /Inbox/ })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: /Daemons/ })).toBeVisible()
  await expect(page.getByRole('menuitemradio', { name: 'Sidebar, list and session' })).toBeVisible()
  await page.keyboard.press('Escape')

  // Double-clicking the handle restores default width and brings the inline links and switch back.
  await listHandle.dblclick()
  await expect(header.getByRole('link', { name: /^Inbox/ })).toBeVisible()
  await expect(header.getByRole('link', { name: /^Daemons/ })).toBeVisible()
  await expect(header.getByRole('radiogroup', { name: 'Layout' })).toBeVisible()
})

test('phone 390: no resize handles shown when panes are not docked', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage()
  await page.goto(`${DEMO}#/`)
  await expect(page.locator('section[aria-label="Sessions"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('separator', { name: /^Resize / })).toHaveCount(0)
  const listWidth = Math.round((await page.locator('section[aria-label="Sessions"]').boundingBox())!.width)
  expect(listWidth).toBe(390)
})
