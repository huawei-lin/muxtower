// A long message is shown clamped at 8 lines with Show more (`Clamp`), decided from its measured height. With the
// web font late (`holdWebFont`) it is first drawn in a much narrower fallback. A message of exactly 8 lines there
// fills its box to the clamp without being cut; Inter in, each line wraps and it needs 16, in a box that keeps its
// height, so no ResizeObserver hears of it: it must still be cut then, with Show more.
import { expect, test, type Locator, type Page } from '@playwright/test'
import { DEMO } from './demo'
import { holdWebFont } from './fonts'

const box = (page: Page) => page.getByPlaceholder('Message the agent')
/** The clamped box of the newest message holding `words` (the Clamp around it has its Show more). */
const clampOf = (page: Page, words: string) => page.locator('[style*="max-height"]').filter({ hasText: words }).last()
const linesOf = (clamped: Locator) => clamped.evaluate((el) => Math.round(el.scrollHeight / parseFloat(getComputedStyle(el).lineHeight)))

test('1440 px, the web font late: a message at the clamp that grows past it gets its Show more', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  const font = await holdWebFont(page)
  await page.goto(`${DEMO}#/d/demo/s/plan-launch`)
  await expect(box(page)).toBeVisible({ timeout: 20_000 })
  await font.fallback()
  // A paragraph first, to learn how wide a message's text runs, and how wide a letter of the fallback is.
  await box(page).fill('A paragraph as wide as a message gets. '.repeat(30))
  await box(page).press('Enter')
  const wide = clampOf(page, 'as wide as a message gets')
  await expect(wide).toBeVisible({ timeout: 15_000 })
  // Polled: the message moves from the outbox's row to the conversation's own, and was once measured 0
  // wide: eight empty lines, "1 2 … 8", were sent then.
  const measure = () =>
    wide.evaluate((el) => {
      const draw = document.createElement('canvas').getContext('2d')!
      draw.font = getComputedStyle(el).font
      return Math.floor((0.85 * el.clientWidth) / draw.measureText('x').width) // a monospace fallback: every letter the same
    })
  await expect.poll(measure).toBeGreaterThan(20)
  const perLine = await measure()
  // Eight lines, each 85% of the width in the fallback: 8 lines, the box full but not cut. In Inter, wider: 16.
  const line = 'Check the launch plan before Friday, then the budget. '.repeat(10).slice(0, perLine).trim()
  await box(page).fill([...Array(8)].map((_, i) => `${i + 1} ${line}`).join('\n'))
  await box(page).press('Enter')
  const clamped = clampOf(page, 'Check the launch plan')
  await expect(clamped).toBeVisible({ timeout: 15_000 })
  const sent = clamped.locator('..')
  expect(await font.interIn()).toBe(false) // still the fallback
  // Polled: the sent message moves from the outbox's row to the conversation's own (a new node, the old one gone),
  // which can land between finding the box and reading it.
  await expect.poll(() => linesOf(clamped)).toBe(8)
  await expect(sent.getByRole('button', { name: 'Show more' })).toHaveCount(0)
  await font.release()
  await expect.poll(() => linesOf(clamped)).toBeGreaterThan(8)
  await expect(sent.getByRole('button', { name: 'Show more' })).toBeVisible()
  await context.close()
})
