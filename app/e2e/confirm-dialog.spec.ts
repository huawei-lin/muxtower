// Confirmations with a real keyboard, on the demo's made-up hub: Archive (it can be undone) opens on its
// action and Enter archives; Delete from the archive (it cannot) opens on Cancel and Enter cancels.
import { expect, test, type Page } from '@playwright/test'
import { DEMO } from './demo'

test.setTimeout(120_000) // a cold dev server

async function action(page: Page, name: RegExp) {
  await page.locator('header').getByRole('button', { name: 'More actions' }).first().click()
  await page.getByRole('menuitem', { name }).click()
}

test('Enter archives from the Archive dialog; Enter only cancels a Delete', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 60_000 }) // a cold dev server

  await action(page, /^Archive/)
  const archive = page.getByRole('alertdialog', { name: /^Archive .*\?$/ })
  await expect(archive).toBeVisible()
  const archiveButton = archive.getByRole('button', { name: /^Archive/ })
  await expect(archiveButton).toBeFocused()
  await expect(archiveButton.locator('kbd')).toHaveText('↵') // a mouse is there: its key shows
  await page.keyboard.press('Enter')
  await expect(archive).toBeHidden()

  // archived: its menu now offers Delete from the archive
  await action(page, /^Delete from the archive/)
  const remove = page.getByRole('alertdialog', { name: /^Delete .*\?$/ })
  await expect(remove).toBeVisible()
  await expect(remove.getByRole('button', { name: 'Cancel' })).toBeFocused()
  await expect(remove.getByRole('button', { name: /^Delete/ }).locator('kbd')).toHaveText(/^(⌘|Ctrl\+)↵$/)
  await page.keyboard.press('Enter') // Cancel's
  await expect(remove).toBeHidden()
  await page.locator('header').getByRole('button', { name: 'More actions' }).first().click()
  await expect(page.getByRole('menuitem', { name: /^Delete from the archive/ })).toBeVisible() // still there, archived
  await page.keyboard.press('Escape')
})
