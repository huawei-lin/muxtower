// The list header's Inbox and Daemons links, on the demo's made-up hub: where the sidebar is not docked (a
// phone, a tablet) they are one tap away, touch-sized, with the Inbox's open count; docked, the sidebar has
// them and the header does not. At 360 px the header still fits, its title cut first.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { DEMO } from './demo'

async function start(browser: Browser, width: number, height: number, touch = false, path = '#/') {
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: touch })
  const page = await context.newPage()
  await page.goto(`${DEMO}${path}`)
  await expect(page.getByPlaceholder('Search sessions').first()).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
  return page
}

const header = (page: Page) => page.locator('[data-component="session list"]').first().locator('> :first-child')
const inbox = (page: Page) => header(page).getByRole('link', { name: /^Inbox/ })
const daemons = (page: Page) => header(page).getByRole('link', { name: /^Daemons/ })

/** The sidebar's Inbox count, the one the header's badge repeats. */
async function sidebarInboxCount(page: Page) {
  await page.getByRole('button', { name: /^Show the sidebar/ }).click()
  const entry = page.getByRole('dialog', { name: 'Navigation' }).getByRole('link', { name: /^Inbox/ })
  await expect(entry).toBeInViewport()
  const count = Number((await entry.textContent())!.replace(/\D/g, '') || 0)
  await page.keyboard.press('Escape')
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
  return count
}

test('phone 390: Inbox and Daemons in the list header, touch-sized, the Inbox counting what the sidebar does', async ({ browser }) => {
  const page = await start(browser, 390, 844, true)
  await expect(inbox(page)).toBeVisible()
  await expect(daemons(page)).toBeVisible()
  for (const link of [inbox(page), daemons(page)]) {
    const box = (await link.boundingBox())!
    expect(box.width).toBeGreaterThanOrEqual(40)
    expect(box.height).toBeGreaterThanOrEqual(40)
  }
  // Between the title and New session.
  const title = (await header(page).getByRole('heading').boundingBox())!
  const add = (await header(page).getByRole('button', { name: 'New session' }).boundingBox())!
  const inboxBox = (await inbox(page).boundingBox())!
  const daemonsBox = (await daemons(page).boundingBox())!
  expect(inboxBox.x).toBeGreaterThanOrEqual(title.x + title.width)
  expect(daemonsBox.x).toBeGreaterThan(inboxBox.x)
  expect(add.x).toBeGreaterThan(daemonsBox.x)

  const open = await sidebarInboxCount(page)
  expect(open).toBeGreaterThan(0) // the demo has open items
  await expect(inbox(page)).toHaveAccessibleName(`Inbox, ${open} open`)
  await expect(inbox(page).locator('[data-component="corner mark"]')).toHaveText(String(open))
  await expect(inbox(page).locator('[data-component="corner mark"]')).toHaveAttribute('data-tone', 'neutral') // a tally, not an alert
  await expect(daemons(page)).toHaveAccessibleName('Daemons') // the demo's daemons are well: no dot
  await expect(daemons(page).locator('[data-component="corner mark"]')).toHaveCount(0)
})

test('phone 390: the links go to the Inbox and the Daemons page', async ({ browser }) => {
  const page = await start(browser, 390, 844, true)
  await expect(inbox(page)).toHaveAttribute('href', /#\/inbox$/)
  await expect(daemons(page)).toHaveAttribute('href', /#\/daemons$/)
  await inbox(page).click()
  await expect(page.getByRole('dialog', { name: 'Inbox' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Inbox' })).toHaveCount(0)
  await daemons(page).click()
  await expect(page.getByRole('heading', { name: 'Daemons', level: 1 })).toBeVisible()
  expect(page.url()).toMatch(/#\/daemons$/)
})

test('tablet 900: the Inbox link is marked while the Inbox is open beside the list', async ({ browser }) => {
  const page = await start(browser, 900, 800, false, '#/inbox')
  await expect(page.locator('[data-component="inbox"]')).toBeVisible()
  await expect(inbox(page)).toHaveAttribute('aria-current', 'page')
  await expect(daemons(page)).not.toHaveAttribute('aria-current', 'page')
})

test('desktop 1440: with the sidebar docked, the header has no Inbox or Daemons link', async ({ browser }) => {
  const page = await start(browser, 1440, 900)
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toBeVisible()
  await expect(header(page).getByRole('button', { name: 'New session' })).toBeVisible()
  await expect(inbox(page)).toHaveCount(0)
  await expect(daemons(page)).toHaveCount(0)
})

test('phone 360: the header fits, nothing overflows, a long title is cut', async ({ browser }) => {
  const folder = `/home/me/${'a-very-long-folder-name-'.repeat(4)}end`
  const page = await start(browser, 360, 800, true, `#/?folder=${encodeURIComponent(folder)}`)
  await expect(inbox(page)).toBeVisible()
  const h1 = header(page).getByRole('heading', { level: 1 })
  await expect(h1).toBeVisible()
  expect(await h1.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true) // cut with an ellipsis, not wrapped
  for (const control of [
    inbox(page),
    daemons(page),
    header(page).getByRole('button', { name: 'New session' }),
    header(page).getByRole('button', { name: /^Show the sidebar/ }),
  ]) {
    const box = (await control.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(360)
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  expect(await header(page).evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
})
