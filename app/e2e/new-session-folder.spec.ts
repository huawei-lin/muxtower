import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

for (const typed of [false, true]) {
  test(`a ${typed ? 'typed' : 'prefilled'} home path follows the selected computer`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(`${DEMO}#/?group=project`)
    await page.getByRole('button', { name: 'New session in acme/web-app', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: 'New session' })
    const directory = dialog.getByRole('combobox', { name: 'Directory' })
    await expect(directory).toHaveValue('~/code/web-app')

    const path = typed ? '~/projects/scratch' : '~/code/web-app'
    if (typed) await directory.fill(path)
    await dialog.getByRole('button', { name: 'laptop', exact: true }).click()
    await expect(directory).toHaveValue(path)
    await dialog.getByRole('button', { name: 'Start', exact: true }).click()
    await expect(page).toHaveURL(/\/s\/laptop~new-1/)
    const cwd = await page.evaluate(async () => {
      const response = await fetch('https://daemon.demo.invalid/v1/sessions/laptop~new-1')
      return (await response.json()).cwd
    })
    expect(cwd).toBe(path.replace('~', '/Users/dev'))
  })
}

test('selecting a project in the sidebar prefills the list header New session dialog and resets form between launches', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`${DEMO}#/`)
  await page
    .getByRole('navigation', { name: 'Sessions' })
    .getByRole('link', { name: /acme\/web-app/ })
    .click()
  const headerAdd = page.locator('[data-component="session list"] header').getByRole('button', { name: 'New session in acme/web-app' })
  await headerAdd.click()

  const dialog = page.getByRole('dialog', { name: 'New session' })
  await expect(dialog.getByRole('combobox', { name: 'Directory' })).toHaveValue('~/code/web-app')
  await expect(dialog.getByLabel(/Role in acme\/web-app/)).toBeVisible()
  await expect(dialog.getByRole('textbox', { name: /First message/ })).toBeFocused()

  await dialog.getByRole('textbox', { name: /^Name/ }).fill('checkout-fix')
  await dialog.getByRole('textbox', { name: /First message/ }).fill('Fix checkout')
  await dialog.getByRole('button', { name: 'Start', exact: true }).click()
  await expect(dialog).toBeHidden()

  // Re-opening starts a fresh form with no leftover Name or First message.
  await headerAdd.click()
  await expect(dialog.getByRole('combobox', { name: 'Directory' })).toHaveValue('~/code/web-app')
  await expect(dialog.getByRole('textbox', { name: /^Name/ })).toHaveValue('')
  await expect(dialog.getByRole('textbox', { name: /First message/ })).toHaveValue('')
})
