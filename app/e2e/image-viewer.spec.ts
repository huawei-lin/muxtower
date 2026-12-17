import { expect, test } from '@playwright/test'
import { DEMO } from './demo'
import { settled } from './settled'

test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2, reducedMotion: 'reduce' })

test('a pinch follows its midpoint, then the remaining finger pans without changing slides', async ({ page }) => {
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await page.getByRole('radio', { name: /^Conversation/ }).click({ timeout: 20_000 })
  await page.getByRole('img', { name: 'billing-vat.png' }).click()
  const picture = page.getByTestId('image-stage').getByRole('img', { name: 'billing-vat.png' })
  await picture.evaluate((img: HTMLImageElement) => img.decode())
  await settled(page)
  const before = (await picture.boundingBox())!
  const center = Math.round(before.x + before.width / 2)
  const y = Math.round(before.y + before.height / 2)
  const cdp = await page.context().newCDPSession(page)
  const finger = (id: number, x: number) => ({ id, x: center + x, y })
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', ...touchPoints: ReturnType<typeof finger>[]) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints })

  // Keep the same image point under the fingers as they spread and move right.
  await touch('touchStart', finger(1, -65), finger(2, 35))
  await touch('touchMove', finger(1, -105), finger(2, 95))
  const focal = center - 15 - before.x
  const check = (offset: number) =>
    expect
      .poll(async () => {
        const box = await picture.boundingBox()
        if (!box) return Infinity
        return Math.max(Math.abs(box.width - 2 * before.width), Math.abs(box.x + 2 * focal - (center + offset)))
      })
      .toBeLessThan(2)
  await check(-5)
  // End only the right contact. The left one still belongs to this gesture.
  await touch('touchEnd', finger(2, 95))
  await touch('touchMove', finger(1, -35))
  await touch('touchEnd')
  await check(65)
  expect(await page.evaluate(() => window.visualViewport?.scale)).toBe(1)
})
