import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

test('a project prefill uses the home of the selected computer', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(`${DEMO}#/?group=project`)
  await page.getByRole('button', { name: 'New session in acme/web-app', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'New session' })
  const directory = dialog.getByRole('combobox', { name: 'Directory' })
  await expect(directory).toHaveValue('~/code/web-app')

  await dialog.getByRole('button', { name: 'laptop', exact: true }).click()
  await expect(directory).toHaveValue('/home/dev/code/web-app')
  await dialog.getByRole('button', { name: 'Start', exact: true }).click()
  await expect(page).toHaveURL(/\/s\/laptop~new-1/)
})
