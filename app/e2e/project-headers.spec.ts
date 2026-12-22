import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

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
    await settled(page) // the last move played: a menu opened on a sliding header may open out of view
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
