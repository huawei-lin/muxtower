import { expect, test } from '@playwright/test'
import { openDemo } from './demo'

for (const width of [320, 1440]) {
  test('side chat keeps the main draft separate at ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 840 })
    await openDemo(page, '#/d/demo/s/docs')
    const open = page.getByRole('button', { name: 'Open side chat' })
    await expect(open).toBeVisible()
    const main = page.locator('textarea:visible').first()
    await main.fill('Main draft')
    await open.click()
    const dialog = page.getByRole('dialog', { name: 'Side chat' })
    const box = dialog.getByLabel('Side chat question')
    await box.fill('Which section?')
    await dialog.getByRole('button', { name: 'Send side chat message' }).click()
    await expect(dialog.getByText(/Demo side-chat reply/)).toBeVisible()
    expect(await dialog.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
    await dialog.getByRole('button', { name: 'New side chat' }).click()
    await expect(dialog.getByText('Ask on the side')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(main).toHaveValue('Main draft')
  })
}
