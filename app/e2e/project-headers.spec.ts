import { expect, test, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

// A project's header in the list (grouped by project) is not drawn again when another session opens: what it does
// (put in order by its handle or its menu, folded, a new session by its "+") still does it, after some were opened.

const list = (page: Page) => page.locator('section[aria-label="Sessions"]')
const more = (page: Page) => list(page).getByRole('button', { name: /^More for / })
/** The projects, in the order shown. */
const projects = async (page: Page) =>
  (await more(page).evaluateAll((all) => all.map((b) => b.getAttribute('aria-label')!))).map((l) => l.slice(9))

/** Until nothing in the list slides any more (what spins goes on for ever). */
const settled = (page: Page) =>
  page.waitForFunction(() =>
    document.getAnimations().every((a) => a.playState !== 'running' || a.effect?.getComputedTiming().endTime === Infinity),
  )

async function openedTwo(page: Page) {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await openDemo(page)
  await expect(more(page).nth(2)).toBeVisible()
  const rows = list(page).locator('[data-row-link]:visible')
  for (const i of [1, 3]) {
    await rows.nth(i).click()
    await expect(rows.nth(i)).toHaveAttribute('aria-current', 'page')
  }
  await list(page).getByRole('heading', { level: 3 }).first().scrollIntoViewIfNeeded()
}

test('Move down and Move up, one after the other, each by the order as it is then', async ({ page }) => {
  await openedTwo(page)
  const [a, b, c, ...rest] = await projects(page)
  const move = async (project: string, how: string) => {
    await page.getByRole('button', { name: `More for ${project}`, exact: true }).click()
    await page.getByRole('menuitem', { name: how }).click()
  }
  await move(a!, 'Move down')
  await expect.poll(() => projects(page)).toEqual([b, a, c, ...rest])
  await move(a!, 'Move down')
  await expect.poll(() => projects(page)).toEqual([b, c, a, ...rest])
  await move(c!, 'Move up')
  await expect.poll(() => projects(page)).toEqual([c, b, a, ...rest])
})

test('dragged by its handle past the next one, a project stays there; the drop folds nothing', async ({ page }) => {
  await openedTwo(page)
  const [a, b, ...rest] = await projects(page)
  const header = (project: string) => list(page).getByRole('heading', { level: 3 }).filter({ hasText: project }).first()
  const fold = (project: string) => header(project).locator('button[aria-expanded]:not([aria-haspopup])')
  // Folded, so that the next one is near.
  for (const p of [a!, b!]) {
    await fold(p).click()
    await expect(fold(p)).toHaveAttribute('aria-expanded', 'false')
  }
  await settled(page) // the folds played
  await header(a!).hover()
  const from = (await page.getByRole('button', { name: `Move ${a}`, exact: true }).boundingBox())!
  const to = (await header(b!).boundingBox())!
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2)
  await page.mouse.down()
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2 + 8, { steps: 4 })
  await page.mouse.move(from.x + from.width / 2, to.y + to.height * 0.8, { steps: 10 })
  await page.mouse.up()
  await expect.poll(() => projects(page)).toEqual([b, a, ...rest])
  await expect(fold(a!)).toHaveAttribute('aria-expanded', 'false')
})

test('its + asks for a new session in that project', async ({ page }) => {
  await openedTwo(page)
  const [, b] = await projects(page)
  await page.getByRole('button', { name: `New session in ${b}`, exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText(b!.split('/').pop()!)
})

test('a menu opened while a session clicked before is still loading stays in view when it comes', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await openDemo(page)
  await expect(more(page).nth(2)).toBeVisible()
  // The session's page comes only when let go (a slow network): what the click asks for from now on waits.
  let letGo = () => {}
  const held = new Promise<void>((resolve) => (letGo = resolve))
  let waiting = 0
  await page.route('**/src/**', async (route) => {
    waiting++
    await held
    await route.continue()
  })
  await list(page).locator('[data-row-link]:visible').nth(1).click()
  await expect.poll(() => waiting).toBeGreaterThan(0)
  // Meanwhile the reader goes on down the list and opens a project's menu there.
  const button = more(page).nth(2)
  const box = (await list(page).boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  for (let i = 0; i < 20 && ((await button.boundingBox())?.y ?? Infinity) > 500; i++) {
    await page.mouse.wheel(0, 150)
    await page.waitForTimeout(50)
  }
  await button.click()
  const item = page.getByRole('menuitem', { name: 'Move up' })
  await expect(item).toBeInViewport()
  const at = await button.boundingBox()
  letGo()
  await routeDrawn(page.locator('section:has(textarea) header h1'))
  await expect(list(page).locator('[aria-current="page"]')).toHaveCount(1)
  await page.waitForTimeout(300) // what its coming sets off
  await expect(item).toBeInViewport()
  expect((await button.boundingBox())!.y).toBeCloseTo(at!.y, 0)
})
