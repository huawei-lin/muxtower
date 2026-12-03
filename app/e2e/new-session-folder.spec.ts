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
