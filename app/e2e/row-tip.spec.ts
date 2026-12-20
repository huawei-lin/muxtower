import { expect, test, type Locator } from '@playwright/test'
import { DEMO } from './demo'

// A clipped card still has its full bounding box. Make it hit-testable just for this
// measurement: the bottom line should paint above the next row, even across the swipe clip.
async function painted(card: Locator) {
  await expect(card).toBeVisible()
  await expect
    .poll(() =>
      card.evaluate((el) => {
        const box = el.getBoundingClientRect()
        const inert = el.inert
        const events = el.style.pointerEvents
        el.inert = false
        el.style.pointerEvents = 'auto'
        const hit = document.elementFromPoint(box.left + box.width / 2, box.bottom - 3)
        el.style.pointerEvents = events
        el.inert = inert
        return el.contains(hit) && box.top >= 0 && box.left >= 0 && box.right <= innerWidth
      }),
    )
    .toBe(true)
}

test('row tips paint over adjacent sessions, flip at the bottom and leave with their row', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 700 })
  await page.goto(`${DEMO}#/?group=status`) // the rows it was measured on: grouped by status, so web-app is near the top
  const rows = page.locator('[data-swipe-row] a[data-row-link]')
  const row = rows.and(page.locator('[href$="/s/web-app?group=status"]')).first()
  await expect(row).toBeVisible()
  await page.keyboard.press('Tab')
  await row.evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await row.focus()
  const card = page.locator('[data-mark-card]:visible')
  await painted(card)
  await expect(row).toBeFocused()
  await row.evaluate((el) => el.scrollIntoView({ block: 'end' }))
  await expect.poll(async () => (await card.boundingBox())!.y < (await row.boundingBox())!.y).toBe(true)
  await painted(card)
  await rows.last().evaluate((el) => el.scrollIntoView({ block: 'end' }))
  await expect(card).toHaveCount(0)
  await expect(row).toBeFocused()
  await row.evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await painted(card)
  await row.blur()
  await expect(page.locator('[data-mark-card]')).toHaveCount(0)
  await row.locator('[data-avatar]').hover()
  const tip = page.locator('[data-avatar-tip]')
  await painted(tip)
  await page.mouse.move(0, 0)
  await expect(tip).toHaveCount(0)
})
