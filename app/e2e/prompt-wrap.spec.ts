import { expect, test, type Locator, type Page } from '@playwright/test'
import type { Step } from '../src/demo/world'
import { DEMO } from './demo'

const token = 'ABC123'.repeat(40)
const message = [
  'START Check the release notes. ' + 'Keep the first words visible on every line. '.repeat(4),
  'Tabs:\tvalue\tNotes\tPlan',
  'Link https://example.com/' + 'verylongpath'.repeat(18),
  'Hash ' + token,
  '日本語で折り返しを確認します。'.repeat(9),
  'END of message',
].join('\n')

type Clip = { hold(): void; play(id: string, steps: Step[]): void }

async function echo(page: Page, status: 'pending' | null) {
  await page.evaluate(
    ({ status, text }) => {
      const clip = (window as unknown as { muxtowerClip: Clip }).muxtowerClip
      clip.play('plan-launch', [{ after: 0, items: [{ seq: 1001, kind: 'prompt', text, status, at: new Date().toISOString() }] }])
    },
    { status, text: message },
  )
}

// The log can have no horizontal scrollbar even when the beginning of every line is off its left edge.
async function check(body: Locator) {
  await expect(body).toHaveJSProperty('textContent', message)
  const bounds = await body.evaluate((el, token) => {
    // The room a row gives its content: the padded wrapper inside it, less its padding.
    const content = el.closest('[data-row-content]')!
    const box = content.getBoundingClientRect()
    const style = getComputedStyle(content)
    const row = { left: box.left + parseFloat(style.paddingLeft), right: box.right - parseFloat(style.paddingRight) }
    const bubble = el.parentElement!.parentElement!.getBoundingClientRect()
    const log = el.closest('[role=log]')!.getBoundingClientRect()
    const range = new Range()
    range.selectNodeContents(el)
    const lines = [...range.getClientRects()]
    const start = el.textContent!.indexOf(token)
    range.setStart(el.firstChild!, start)
    range.setEnd(el.firstChild!, start + token.length)
    return {
      left: bubble.left - Math.max(row.left, log.left),
      right: Math.min(row.right, log.right) - bubble.right,
      textLeft: Math.min(...lines.map((r) => r.left)) - bubble.left,
      textRight: bubble.right - Math.max(...lines.map((r) => r.right)),
      wraps: range.getClientRects().length,
    }
  }, token)
  expect(bounds.left).toBeGreaterThanOrEqual(-1)
  expect(Math.abs(bounds.right)).toBeLessThanOrEqual(1)
  expect(bounds.textLeft).toBeGreaterThan(0)
  expect(bounds.textRight).toBeGreaterThan(0)
  expect(bounds.wraps).toBeGreaterThan(1)
  return bounds.wraps
}

for (const width of [1568, 390]) {
  test(`long prompt stays inside the conversation from queue to delivery at ${width}px`, async ({ browser }) => {
    const mobile = width === 390
    const page = await browser.newPage({ viewport: { width, height: 960 }, hasTouch: mobile, isMobile: mobile })
    await page.goto(`${DEMO}?clip&queued=plan-launch#/d/demo/s/plan-launch`)
    const composer = page.getByPlaceholder('Message the agent')
    await expect(composer).toBeVisible({ timeout: 20000 })
    await page.evaluate(() => (window as unknown as { muxtowerClip: Clip }).muxtowerClip.hold())
    if (!mobile) await page.getByRole('separator', { name: 'Resize session list' }).press('ArrowRight')
    await composer.focus()
    await page.keyboard.insertText(message)
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    await check(page.locator('[data-outgoing="queued"]').getByText(token))
    await echo(page, 'pending')
    await check(page.locator('[data-waiting]').getByText(token))
    await echo(page, null)
    await expect(page.locator('[data-waiting]')).toHaveCount(0)
    const body = page.locator('[data-seq="1001"]').getByText(token)
    const wraps = await check(body)
    const clamp = body.locator('..')
    await clamp.getByRole('button', { name: 'Show more' }).click()
    await expect(clamp.getByRole('button', { name: 'Show less' })).toBeVisible()
    await check(body)
    await page.setViewportSize({ width: mobile ? 320 : 1100, height: 960 })
    await expect.poll(() => check(body)).toBeGreaterThan(wraps)
    await clamp.getByRole('button', { name: 'Show less' }).click()
    await expect(body).toHaveAttribute('data-clamped', '')
    await check(body)
    await page.close()
  })
}
