// Dragging the docked navigation sidebar and session list handles resizes them smoothly, keeps adjacent
// panes flush with no gap, persists across reloads, and resets on double-click.
import { expect, test, type Locator, type Page } from '@playwright/test'
import type { Session } from '../src/lib/api/types'
import { openDemo } from './demo'
import { messageBox } from './message-box'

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
  await openDemo(page, '#/d/demo/s/web-app')
  await messageBox(page, { prompt: true })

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

test('the keyboard and an abandoned drag announce the rendered width, also when clamped', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, '#/d/demo/s/web-app')
  await messageBox(page, { prompt: true }) // the keys under it, later
  const handle = page.getByRole('separator', { name: 'Resize session list' })
  const list = page.locator('section[aria-label="Sessions"]').first()
  const width = async (px: number) => {
    await expect(handle).toHaveAttribute('aria-valuenow', String(px))
    await expect(list).toHaveCSS('width', `${px}px`)
  }
  await width(384)
  await handle.press('Shift+ArrowRight')
  await width(432)
  await page.getByRole('button', { name: /^Show keys/ }).click()
  const composer = page.getByPlaceholder('Message the agent')
  await composer.focus()
  await composer.evaluate((el) => el.addEventListener('keydown', () => el.setAttribute('data-key-received', 'yes'), { capture: true }))
  const box = (await handle.boundingBox())!
  const x = box.x + box.width / 2
  await page.mouse.move(x, 300)
  await page.mouse.down()
  await page.mouse.move(x - 80, 300)
  await width(352)
  await expect(composer).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(composer).not.toHaveAttribute('data-key-received', 'yes')
  await page.mouse.up()
  await width(432)

  await page.setViewportSize({ width: 1024, height: 800 })
  await width(400)
  await expect(handle).toHaveAttribute('aria-valuemax', '400')
  await handle.press('ArrowLeft')
  await width(384)
  await handle.press('Home')
  await width(320)
  await page.setViewportSize({ width: 1440, height: 900 })
  await width(384)
})

test('the narrowest docked list keeps its links, row name, project and marks', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, '?clip#/d/demo/s/web-app')
  await page.getByRole('radio', { name: 'List and session', exact: true }).click()
  const list = page.locator('section[aria-label="Sessions"]').first()
  const header = list.locator('header').first()
  await header.getByRole('button', { name: 'List options' }).click()
  await page.getByRole('menuitemradio', { name: 'Role', exact: true }).click()
  const project = 'acme/customer-tools'
  await page.evaluate((project) => {
    const clip = (window as unknown as { muxtowerClip: { add: (fields: Partial<Session>) => void } }).muxtowerClip
    clip.add({
      id: 'metrics',
      name: 'Metrics migration',
      team_role: 'PM',
      project,
      project_source: 'set',
      cwd: '/home/dev/code/metrics',
      machine: 'laptop',
      notify: 'needs',
      auto_read: true,
    })
  }, project)
  const handle = page.getByRole('separator', { name: 'Resize session list' })
  await dragBy(page, handle, -180)
  await expect(list).toHaveCSS('width', '320px')
  await expect(header.getByRole('link', { name: /^Todo/ })).toBeVisible()
  await expect(header.getByRole('link', { name: /^Settings/ })).toBeVisible()
  expect(await header.evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0)
  const row = list.locator('[data-row-link]').filter({ hasText: 'Metrics migration' })
  await expect(row.getByTitle(project)).toBeVisible()
  await page.evaluate(() => document.fonts.ready.then(() => undefined))
  const name = (await row.locator('[data-row-name]').boundingBox())!
  const tag = (await row.getByTitle(project).boundingBox())!
  expect(name.width).toBeGreaterThan(tag.width)
  expect(tag.width).toBeGreaterThan(0)
  const marks = row.locator('[data-mark-strip]')
  expect(tag.x + tag.width).toBeLessThanOrEqual((await marks.boundingBox())!.x)
  expect(
    await marks.evaluate((strip) => {
      const rect = strip.getBoundingClientRect()
      const icons = [...strip.querySelectorAll('svg')].map((icon) => icon.getBoundingClientRect())
      return icons.length > 1 && icons.every((icon, i) => icon.left >= (icons[i - 1]?.right ?? rect.left) && icon.right <= rect.right)
    }),
  ).toBe(true)
})

test('phone 390: no resize handles shown when panes are not docked', async ({ browser }) => {
  const page = await openDemo(browser, '#/', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })
  await expect(page.locator('section[aria-label="Sessions"]')).toBeVisible()
  await expect(page.getByRole('separator', { name: /^Resize / })).toHaveCount(0)
  const listWidth = Math.round((await page.locator('section[aria-label="Sessions"]').boundingBox())!.width)
  expect(listWidth).toBe(390)
  await openDemo(page, '#/d/demo/s/web-app')
  await page.getByRole('button', { name: /^Show sessions/ }).tap()
  await expect(page.getByRole('dialog', { name: 'Sessions' })).toBeVisible()
  await expect(page.getByRole('separator', { name: /^Resize / })).toHaveCount(0)
})

test('the docked touch divider leaves every key reachable at the narrowest split', async ({ browser }) => {
  const page = await openDemo(browser, '#/d/demo/s/web-app', { viewport: { width: 768, height: 844 }, hasTouch: true, isMobile: true })
  await messageBox(page, { prompt: true })
  await page.getByRole('button', { name: /^Show keys/ }).tap()
  const keys = page.getByRole('toolbar', { name: 'Keys' })
  await expect(keys).toBeVisible()
  const handle = page.getByRole('separator', { name: 'Resize session list' })
  const edge = (await handle.boundingBox())!
  const first = (await keys.getByRole('button', { name: 'Escape', exact: true }).boundingBox())!
  expect(edge.x + edge.width).toBeLessThanOrEqual(first.x)
  await expect
    .poll(() =>
      keys.locator('button').evaluateAll((buttons) =>
        buttons.every((button) => {
          const b = button.getBoundingClientRect()
          return button.contains(document.elementFromPoint(b.left + 1, b.top + b.height / 2))
        }),
      ),
    )
    .toBe(true)
})

test('a shrinking viewport bounds the drag and its commit, while Escape preserves the preference', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, '#/d/demo/s/web-app')
  const handle = page.getByRole('separator', { name: 'Resize session list' })
  const list = page.locator('section[aria-label="Sessions"]').first()
  const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem('muxtower.layout') ?? '{}').state?.listWidth)
  for (const action of ['cancel', 'release', 'release without another move']) {
    await handle.press('Home')
    await handle.press('Shift+ArrowRight')
    await expect(handle).toHaveAttribute('aria-valuenow', '432')
    const b = (await handle.boundingBox())!
    const x = b.x + b.width / 2
    await page.mouse.move(x, 300)
    await page.mouse.down()
    await page.mouse.move(x + 80, 300)
    await expect(handle).toHaveAttribute('aria-valuenow', '512')
    await page.setViewportSize({ width: 1024, height: 900 })
    await expect(handle).toHaveAttribute('aria-valuemax', '400')
    await expect(handle).toHaveAttribute('aria-valuenow', '400')
    if (action !== 'release without another move') await page.mouse.move(x + 108, 300)
    await expect(handle).toHaveAttribute('aria-valuenow', '400')
    await expect(list).toHaveCSS('width', '400px')
    if (action === 'cancel') await page.keyboard.press('Escape')
    await page.mouse.up()
    await expect(handle).toHaveAttribute('aria-valuenow', '400')
    const expected = action === 'cancel' ? 432 : 400
    expect(await saved()).toBe(expected)
    await page.setViewportSize({ width: 1440, height: 900 })
    await expect(list).toHaveCSS('width', `${expected}px`)
  }
})
