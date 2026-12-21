import { expect, test, type Page } from '@playwright/test'
import { DEMO } from './demo'

// The list's Group by menu (`GROUP_OPTIONS` in model/query.ts): each grouping with its one line, Project for
// anyone who has not chosen, each pick grouping the demo's list, and a value kept by an older app still
// meaning its grouping. The menu's order and gating are in `list-menu.test.tsx`.

/** A group of the list each grouping shows in the demo (its header is a region named by it). */
const SHOWS: Record<string, string> = {
  Project: 'acme/web-app',
  Status: 'Needs you',
  Role: 'PM',
  Machine: 'build-box',
  Agent: 'Codex',
  Source: 'muxtower',
  'No grouping': 'Sessions',
}

const menuButton = (page: Page) => page.getByRole('button', { name: 'List options' })
const option = (page: Page, label: string) => page.getByRole('menuitemradio', { name: label, exact: true })

async function openMenu(page: Page) {
  await menuButton(page).click({ timeout: 20_000 })
  await expect(page.getByRole('menu')).toBeVisible()
}

for (const width of [368, 1280]) {
  test(`${width}: every grouping says what it does, Project is the default, and each pick groups the list`, async ({ page }) => {
    test.setTimeout(60_000)
    await page.setViewportSize({ width, height: 900 })
    await page.goto(DEMO)
    await openMenu(page)
    const items = page.getByRole('menuitemradio')
    const labels: string[] = []
    for (const item of await items.all()) {
      await expect(item.locator('[data-detail]')).toBeVisible()
      labels.push((await item.locator('[data-detail]').evaluate((d) => d.previousElementSibling?.textContent)) ?? '')
    }
    expect(labels).toEqual(['Project', 'Status', 'Role', 'Machine', 'Agent', 'Source', 'No grouping']) // the demo has one account
    await expect(option(page, 'Project')).toHaveAttribute('aria-checked', 'true')
    // Nothing runs past the screen, the sheet on a phone or the menu on a desktop.
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)
    const menu = (await page.getByRole('menu').boundingBox())!
    expect(menu.x).toBeGreaterThanOrEqual(0)
    expect(menu.x + menu.width).toBeLessThanOrEqual(width + 0.5)
    await page.screenshot({ path: test.info().outputPath(`group-by-${width}.png`) })
    await page.keyboard.press('Escape')

    for (const [label, region] of Object.entries(SHOWS)) {
      await openMenu(page)
      await option(page, label).click()
      await expect(page.getByRole('menu')).toHaveCount(0)
      await expect(page.getByRole('region', { name: region, exact: true }).first(), `${label} shows ${region}`).toBeVisible()
      await openMenu(page)
      await expect(option(page, label)).toHaveAttribute('aria-checked', 'true')
      await page.keyboard.press('Escape')
    }
  })
}

/** Opens the demo with the list's preferences as a browser kept them (`muxtower.list`, zustand persist). The demo
 *  drops what it stored on each visit (`demo/reset.ts`, under `muxtower-demo:`): this one key is kept through that
 *  clearing, as a real app keeps it. */
async function withSaved(page: Page, group: unknown) {
  await page.addInitScript((group) => {
    const key = 'muxtower-demo:muxtower.list'
    localStorage.setItem(key, JSON.stringify({ state: { group, folded: [], collapsed: [] }, version: 1 }))
    const remove = Storage.prototype.removeItem
    Storage.prototype.removeItem = function (name: string) {
      if (name !== key) return remove.call(this, name)
      Storage.prototype.removeItem = remove // kept through the reset's one clearing only
    }
  }, group)
  await page.goto(DEMO)
}

test('a grouping an older app saved still groups the list as it means: folder is now Machine', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await withSaved(page, 'folder')
  await expect(page.getByRole('region', { name: 'build-box', exact: true }).first()).toBeVisible({ timeout: 20_000 })
  await openMenu(page)
  await expect(option(page, 'Machine')).toHaveAttribute('aria-checked', 'true')
})

test('a link with an older grouping still opens it: ?group=folder is Machine', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto(`${DEMO}#/?group=folder`)
  await expect(page.getByRole('region', { name: 'build-box', exact: true }).first()).toBeVisible({ timeout: 20_000 })
})

test('a device that kept the old default, status, stays on it; one that kept nothing known gets Project', async ({ browser }) => {
  for (const [saved, label] of [
    ['status', 'Status'],
    ['bogus', 'Project'],
  ] as const) {
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage()
    await withSaved(page, saved)
    await expect(page.getByRole('region', { name: SHOWS[label], exact: true }).first()).toBeVisible({ timeout: 20_000 })
    await openMenu(page)
    await expect(option(page, label)).toHaveAttribute('aria-checked', 'true')
    // Read, never rewritten.
    expect(await page.evaluate(() => JSON.parse(localStorage.getItem('muxtower.list')!).state.group)).toBe(saved) // the page's storage is the demo's
    await page.close()
  }
})
