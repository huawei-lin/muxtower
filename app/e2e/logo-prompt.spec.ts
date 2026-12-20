// The prompt to download vendor logos atop the session list, on the demo's `?logos` knob (its hub has them on,
// none downloaded; the demo serves made-up generic shapes, never a vendor's logo). What shows when is vitest's
// (first-visit-prompt.test.tsx); here the real page: it shows, a Dismiss survives a reload (`?keep`: the demo
// keeps its storage), and Download asks the hub's existing fetch (`PUT /v1/runtimes/marks`, answered in the page
// by the demo, which keeps each body in `window.muxtowerMarksPuts`).
import { expect, test, type Browser } from '@playwright/test'
import { DEMO } from './demo'

test.setTimeout(60_000) // a cold dev server's first page

const PROMPT = 'Vendor logos are on, but none are downloaded yet.'
const SHOTS = process.env.MUXTOWER_E2E_SHOTS

async function open(browser: Browser, query: string, width = 1280) {
  const touch = width < 600
  const page = await (await browser.newContext({ viewport: { width, height: 800 }, hasTouch: touch, isMobile: touch })).newPage()
  await page.goto(`${DEMO}${query}`)
  await expect(page.locator('section[aria-label="Sessions"]')).toBeVisible({ timeout: 30_000 })
  return page
}

for (const width of [1280, 368]) {
  test(`${width}: the prompt shows atop the list, fits, and a Dismiss is remembered across a reload`, async ({ browser }) => {
    const page = await open(browser, '?logos=none&keep', width)
    const prompt = page.getByRole('status', { name: 'Vendor logos' })
    await expect(prompt).toContainText(PROMPT)
    await page.reload() // not dismissed: asked again on the next visit
    await expect(prompt).toContainText(PROMPT, { timeout: 30_000 })
    const box = (await prompt.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width) // no overflow at a narrow phone's width
    for (const name of ['Download', 'Dismiss']) {
      const b = (await prompt.getByRole('button', { name }).boundingBox())!
      expect(b.x + b.width).toBeLessThanOrEqual(box.x + box.width)
    }
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/logo-prompt-${width}.png` })
    await prompt.getByRole('button', { name: 'Dismiss' }).click()
    await expect(prompt).toBeHidden()
    await page.reload()
    await expect(page.locator('section[aria-label="Sessions"]')).toBeVisible({ timeout: 30_000 })
    // The hub's answer is in (the rows' marks ask it too) and drawn: had it been forgotten, the prompt would show.
    await page.waitForFunction(() => ((window as unknown as { muxtowerMarksGets?: number }).muxtowerMarksGets ?? 0) > 0)
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    await expect(page.getByText(PROMPT)).toHaveCount(0)
    expect(await page.evaluate(() => (window as unknown as { muxtowerMarksPuts?: unknown[] }).muxtowerMarksPuts)).toBeUndefined()
  })
}

test('Download asks the hub to fetch the logos (the Settings fetch), then the prompt is gone', async ({ browser }) => {
  const page = await open(browser, '?logos=none')
  const prompt = page.getByRole('status', { name: 'Vendor logos' })
  await prompt.getByRole('button', { name: 'Download' }).click()
  await expect(prompt).toBeHidden()
  expect(await page.evaluate(() => (window as unknown as { muxtowerMarksPuts?: unknown[] }).muxtowerMarksPuts)).toEqual([{ enabled: true }])
})

for (const width of [1280, 368]) {
  test(`${width}: a download that fails says so and stays, to try again`, async ({ browser }) => {
    const page = await open(browser, '?logos=fail', width)
    await page.getByRole('status', { name: 'Vendor logos' }).getByRole('button', { name: 'Download' }).click()
    const alert = page.getByRole('alert', { name: 'Vendor logos' })
    await expect(alert).toContainText('Could not reach the logo source.')
    await expect(alert.getByRole('button', { name: 'Try again' })).toBeVisible()
    const box = (await alert.boundingBox())!
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/logo-prompt-error-${width}.png` })
  })
}
