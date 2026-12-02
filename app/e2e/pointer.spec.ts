// What can be pressed shows the pointer (styles/tokens.css): every enabled button on the demo's session view and
// its open menus, whichever component drew it. Menu items keep the arrow, as native menus do.
import { expect, test } from '@playwright/test'

const DEMO = process.env.MUXTOWER_E2E_DEMO ?? 'http://127.0.0.1:4418/'

test('every enabled button shows the pointer; a menu item keeps the arrow', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
  const cursors = () =>
    page
      .locator('button, [role="button"], summary')
      .evaluateAll((all) =>
        all
          .filter((e) => e.getClientRects().length && !(e as HTMLButtonElement).disabled && e.getAttribute('aria-disabled') !== 'true')
          .map((e) => ({ name: e.getAttribute('aria-label') ?? e.textContent?.trim().slice(0, 30), cursor: getComputedStyle(e).cursor })),
      )
  const shown = await cursors()
  expect(shown.length).toBeGreaterThan(10)
  expect(shown.filter((b) => b.cursor !== 'pointer' && b.cursor !== 'not-allowed')).toEqual([])
  await page.getByRole('button', { name: 'More actions' }).first().click()
  const item = page.getByRole('menuitem').first()
  await expect(item).toBeVisible()
  expect(await item.evaluate((e) => getComputedStyle(e).cursor)).toBe('default')
})
