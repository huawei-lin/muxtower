import { expect, test } from '@playwright/test'

for (const mode of ['keyboard', 'touch', 'warm', 'search']) {
  const touch = mode !== 'keyboard'
  test(`collapsing below a long team message keeps the next reply still (${mode})`, async ({ browser }) => {
    const page = await browser.newPage({ viewport: { width: touch ? 320 : 1280, height: 780 }, hasTouch: touch, isMobile: touch })
    const errors: string[] = []
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text())
    })
    await page.goto('/e2e/team-collapse.html?' + mode)
    const log = page.getByRole('log')
    const last = log.getByRole('button', { name: 'Collapse 48 messages · Docs' })
    const header = log.locator('[data-team-group]')
    await expect(log.locator(mode === 'search' ? '[data-seq="104"]' : '[data-seq="161"]')).toBeVisible()
    await page.evaluate(() => document.fonts.ready)
    let down = false
    await expect
      .poll(
        async () => {
          if (mode === 'warm' && !down && (await header.count())) {
            await header.click()
            down = true
          }
          if (await last.count()) return true
          await log.evaluate(async (el, down) => {
            el.scrollTop += ((down ? 1 : -1) * el.clientHeight) / 2
            await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
          }, down)
          return false
        },
        { intervals: [50] },
      )
      .toBe(true)
    if (mode !== 'search') await log.getByRole('button', { name: 'Show more' }).click()
    await expect(log.getByRole('button', { name: 'Show less' })).toBeVisible()
    await last.evaluate((el) => el.scrollIntoView({ block: 'center' }))
    const next = log.locator('[data-seq="105"]')
    await expect(next).toBeInViewport()
    await expect(header).toHaveCount(0)
    const top = () => next.evaluate((el) => el.getBoundingClientRect().top)
    const y = await top()
    if (touch) await last.tap()
    else await last.press('Enter')
    await expect(header).toHaveAttribute('aria-expanded', 'false')
    await expect(next).toBeInViewport()
    // Include the observer's next measurement, not just the initial scroll write.
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    expect(Math.abs((await top()) - y)).toBeLessThanOrEqual(1)
    expect(errors).toEqual([])
    if (!touch) await expect(header).toBeFocused()
    await page.close()
  })
}

test('a live group at the end stays at the end when folded', async ({ page }) => {
  await page.goto('/e2e/team-collapse.html?live')
  const log = page.getByRole('log')
  await log.getByRole('button', { name: 'Collapse 48 messages · Docs' }).click()
  await expect(log.locator('[data-team-group]')).toBeInViewport()
  await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThanOrEqual(1)
  await page.evaluate(() => window.dispatchEvent(new Event('append-reply')))
  await expect(log.locator('[data-seq="105"]')).toBeInViewport()
  await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThanOrEqual(1)
})
