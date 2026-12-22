// Pairing by request on the demo, in a real browser: what only real layout shows. The waiting page an unpaired
// browser sees (`?unpaired`) draws its QR big enough to scan from a phone held 30–50 cm away (`qrSide`: at least
// 240 CSS px, growing with the viewport's short side) on a car's screen, a desktop and a phone, and once a phone
// allows it (`muxtowerAllowPairing`) the session list takes its place. On a phone, Approve a device finds a
// request by its typed code and reviews it, Allow fixed at the bottom; from the internet, the 4 digits typed.
// The flows themselves (polls, claims, finds, denials, limits) are vitest's.
import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

const PHONE = { viewport: { width: 368, height: 800 }, hasTouch: true, isMobile: true }

/** `qrSide` (components/ui/pair-code.tsx), restated: the e2e checks what the browser drew against the rule. */
const expectedSide = (width: number, height: number) =>
  Math.floor(Math.min(Math.min(Math.max(240, Math.min(width, height) * 0.45), 420), width - 32))

async function qrBox(page: Page) {
  const qr = page.locator('img[data-qr-code]')
  await expect(qr).toBeVisible()
  return (await qr.boundingBox())!
}

for (const [name, context] of [
  ['a car screen, 1100×700', { viewport: { width: 1100, height: 700 } }],
  ['a desktop, 1280×800', { viewport: { width: 1280, height: 800 } }],
  ['a phone, 368 wide', PHONE],
] as const) {
  test(`waiting page on ${name}: the short code, the match code, and a QR of at least 240 px wholly in view`, async ({ browser }) => {
    const page = await openDemo(browser, '?unpaired', context)
    await expect(page.getByLabel('Short code K7QM-3XRP')).toBeVisible()
    await expect(page.getByLabel('Match code 4827')).toBeVisible()
    const box = await qrBox(page)
    const { width, height } = context.viewport
    expect(box.width).toBeGreaterThanOrEqual(240)
    expect(Math.round(box.width)).toBe(expectedSide(width, height))
    expect(Math.round(box.height)).toBe(Math.round(box.width))
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    if (width > 400) expect(box.y + box.height).toBeLessThanOrEqual(height) // beside the code, no scroll needed
    await page.context().close()
  })
}

test('waiting page: once a phone allows it, this browser is paired and the session list shows', async ({ browser }) => {
  const page = await openDemo(browser, '?unpaired', { viewport: { width: 1100, height: 700 } })
  await expect(page.getByLabel('Short code K7QM-3XRP')).toBeVisible()
  await page.evaluate(() => (window as unknown as { muxtowerAllowPairing: () => void }).muxtowerAllowPairing())
  await expect(page.locator('section[aria-label="Sessions"]')).toBeVisible()
  await expect(page.locator('[data-component="pair waiting"]')).toHaveCount(0)
  await page.context().close()
})

test('phone: Approve a device finds a typed code, previews it, and reviews it; from the internet Allow waits for the digits', async ({
  browser,
}) => {
  const page = await openDemo(browser, '#/pair/approve', PHONE)
  const field = page.getByRole('textbox', { name: "The other screen's code" })
  await field.fill('x2pd8kva')
  await expect(field).toHaveValue('X2PD-8KVA')
  const line = page.getByRole('button', { name: 'Review “Car Chrome”' })
  await expect(line).toContainText('203.0.113.57')
  await expect(line).not.toContainText('7342') // the digits stay hidden for the internet
  await line.click()
  await expect(page.getByText('From the internet')).toBeVisible()
  const allow = page.getByRole('button', { name: 'Allow' })
  // Deny and Allow fixed at the bottom of the screen.
  const bar = (await allow.boundingBox())!
  expect(bar.y + bar.height).toBeGreaterThan(800 - 80)
  expect(bar.height).toBeGreaterThanOrEqual(40)
  await expect(allow).toBeDisabled()
  await page.getByLabel('Type the 4 digits the other screen shows').fill('7342')
  await expect(allow).toBeEnabled()
  await allow.click()
  await expect(page.getByRole('heading', { name: 'Allowed' })).toBeVisible()
  await page.context().close()
})
