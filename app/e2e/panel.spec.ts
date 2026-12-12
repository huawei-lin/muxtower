// The agent's own panel the owner opened (Claude Code's /config; the demo's `?panel=<id>`): one plain line over
// the terminal and Close (Esc), no choices, no "needs you"; Close sends Esc and the line goes.
import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

const SHOTS = process.env.MUXTOWER_SHOTS

for (const [width, height, touch] of [
  [1280, 800, false],
  [390, 844, true],
] as const) {
  test(`${width}: a panel says so in one line, with Esc to close it`, async ({ browser }) => {
    const page = await (await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: touch })).newPage()
    await page.goto(`${DEMO}?panel=web-app#/d/demo/s/web-app`)
    const strip = page.getByRole('button', { name: /^Settings open in the terminal.*Close \(Esc\)/ })
    await expect(strip).toBeVisible({ timeout: 20_000 })
    await expect(page.getByRole('button', { name: /Deny \(Esc\)/ })).toHaveCount(0)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/panel-${width}.png` })
    await strip.click()
    await expect(strip).toHaveCount(0)
  })
}
