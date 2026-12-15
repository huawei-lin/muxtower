// A machine renamed on its Settings page is shown by its new name on its sessions' rows; its name stays the key
// (the session's id and link). What the rename does in detail is vitest's and the daemon's.
import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

test.setTimeout(60_000) // a cold dev server's first page

test('a machine renamed in Settings is shown so on its sessions', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage()
  await page.goto(DEMO) // the demo's hub lives in the page: moved about in the app, never reloaded
  const list = page.locator('section[aria-label="Sessions"]')
  await expect(list).toBeVisible({ timeout: 30_000 })
  await page.getByRole('link', { name: 'Settings' }).first().click()
  await page
    .getByRole('link', { name: /^Machines/ })
    .first()
    .click()
  await page.getByRole('link', { name: 'laptop: its page' }).click()
  await page.getByRole('button', { name: 'Rename laptop' }).click()
  const box = page.getByRole('textbox', { name: 'Name laptop is shown as' })
  await expect(box).toHaveValue('laptop')
  await box.fill('Studio')
  await box.press('Enter')
  await expect(page.getByText('(laptop)', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Studio' }).first()).toBeVisible() // titled by it too
  await expect(page.getByText('Machines · via build-box')).toBeVisible() // the hub it was reached through
  await expect(page.getByRole('button', { name: 'Remove Studio (laptop)…' })).toBeVisible()
  if (process.env.MUXTOWER_E2E_SHOTS) await page.screenshot({ path: `${process.env.MUXTOWER_E2E_SHOTS}/machine-rename.png` })

  while (!(await list.isVisible())) await page.goBack()
  const row = list.locator('a[data-row-link][href$="/s/laptop~infra"]')
  await expect(row).toBeVisible()
  await expect(row.locator('..')).toContainText('Studio')
  await row.scrollIntoViewIfNeeded()
  if (process.env.MUXTOWER_E2E_SHOTS) await page.screenshot({ path: `${process.env.MUXTOWER_E2E_SHOTS}/machine-tag.png` })
})
