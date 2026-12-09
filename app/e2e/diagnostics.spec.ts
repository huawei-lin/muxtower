// Daemons › Diagnostics folds under its heading (folded by default, remembered on this device), opens from the
// keyboard, and a link into it (`#diagnostics`, `#push-log`) opens it and lands there. On the demo's made-up hub.
import { expect, test, type Browser } from '@playwright/test'
import { DEMO } from './demo'

test.setTimeout(60_000) // a cold dev server

async function open(browser: Browser, hash: string) {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 700 } })).newPage()
  await page.goto(`${DEMO}${hash}`)
  const toggle = page.getByRole('button', { name: 'Diagnostics', exact: true })
  await expect(toggle).toBeVisible({ timeout: 20_000 })
  return { page, toggle }
}

test('folded by default; Enter and Space toggle it from the keyboard, and it is kept', async ({ browser }) => {
  const { page, toggle } = await open(browser, '#/daemons')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(page.getByRole('button', { name: 'Diagnostics details' })).toHaveCount(0)
  await toggle.focus()
  await page.keyboard.press('Enter')
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('button', { name: 'Diagnostics details' })).toBeVisible()
  // Kept on this device (the demo drops what it kept at its next visit, so read it rather than reload).
  const kept = () => page.evaluate(() => JSON.parse(localStorage.getItem('muxtower.daemons-page') ?? '{}').state?.diagnosticsOpen)
  await expect.poll(kept).toBe(true)
  await page.keyboard.press('Space')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(page.getByRole('button', { name: 'Diagnostics details' })).toHaveCount(0)
  await expect.poll(kept).toBe(false)
})

for (const anchor of ['diagnostics', 'push-log']) {
  test(`a link to #${anchor} opens it and scrolls there`, async ({ browser }) => {
    const { page, toggle } = await open(browser, `#/daemons#${anchor}`)
    await expect(toggle).toHaveAttribute('aria-expanded', 'true')
    await expect(page.locator(`#${anchor}`)).toBeInViewport()
  })
}
