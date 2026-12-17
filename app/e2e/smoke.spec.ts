// The app's main path end to end, on the demo's made-up hub, in a real browser: open the app, open a session from
// the list, send it a message, answer an agent's permission prompt; on a phone, open the list's drawer and the
// sidebar over it. What each step does in detail is vitest's (the composer, the prompt's card, the drawers);
// this only says the pieces still work together.
import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

test.setTimeout(60_000) // a cold dev server's first page

test('desktop: open a session from the list, send a message, answer a permission prompt', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage()
  await page.goto(DEMO)
  const list = page.locator('section[aria-label="Sessions"]')
  await expect(list).toBeVisible({ timeout: 30_000 })

  // A session opened from the list, its conversation shown.
  await list.locator('a[data-row-link][href$="/s/web-app"]').click()
  await expect(page).toHaveURL(/\/s\/web-app$/)
  const box = page.getByPlaceholder('Message the agent')
  await expect(box).toBeVisible()
  await page.getByRole('radio', { name: 'Conversation' }).click()
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log).toBeVisible()

  // A message sent: the box empties, and the message is at the conversation's end.
  await box.fill('Also add a legend to the chart')
  await page.locator('[data-component="composer"]').getByRole('button', { name: 'Send', exact: true }).click()
  await expect(box).toHaveValue('')
  await expect(log.getByText('Also add a legend to the chart')).toBeVisible()

  // A session asking for permission: its prompt answered, and the prompt goes.
  await list.locator('a[data-row-link][href$="/s/shop-api"]').click()
  await expect(page).toHaveURL(/\/s\/shop-api$/)
  const session = page.getByRole('region', { name: 'shop-api' })
  const yes = session.getByRole('button', { name: 'Yes', exact: true })
  await expect(yes).toBeVisible()
  await yes.click()
  await expect(session.getByRole('button', { name: /^Yes, and don't ask again/ })).toHaveCount(0)
})

test('phone: the list opens in its drawer, and the sidebar over it', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })).newPage()
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: /^Show sessions/ }).click()
  const list = page.getByRole('dialog', { name: 'Sessions' })
  await expect(list).toHaveAttribute('aria-modal', 'true')
  await expect(list.locator('a[data-row-link]').first()).toBeInViewport()
  await list.getByRole('button', { name: /^Show the sidebar/ }).click()
  await expect(page.locator('[role="dialog"][aria-label="Navigation"]')).toHaveAttribute('aria-modal', 'true')
  await expect(page.getByRole('link', { name: 'Settings' })).toBeInViewport()
})

test('desktop: Settings closes back to the session it was opened from, with its view; opened directly, to the list', async ({
  browser,
}) => {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage()
  await page.goto(DEMO)
  const list = page.locator('section[aria-label="Sessions"]')
  await expect(list).toBeVisible({ timeout: 30_000 })
  await list.locator('a[data-row-link][href$="/s/web-app"]').click()
  await expect(page).toHaveURL(/\/s\/web-app$/)
  await page.getByRole('radio', { name: 'Conversation' }).click()

  // Settings › Voice › a page of it; Back steps within Settings.
  const enter = async () => {
    await page.locator('a[href$="/settings"]').first().click()
    await expect(page).toHaveURL(/#\/settings/)
    await page.locator('a[href$="/settings/voice"]').first().click()
    await expect(page).toHaveURL(/\/settings\/voice$/)
    await page.locator('main a[href*="/settings/voice/"], [aria-label="Settings"] a[href*="/settings/voice/"]').first().click()
    await expect(page).toHaveURL(/\/settings\/voice\/[^/]+$/)
  }
  await enter()
  await page.goBack()
  await expect(page).toHaveURL(/\/settings\/voice$/)
  await page.goForward()
  await expect(page).toHaveURL(/\/settings\/voice\/[^/]+$/)

  // ✕: back to the session, its view as it was.
  await page.getByRole('button', { name: 'Close settings' }).click()
  await expect(page).toHaveURL(/\/s\/web-app$/)
  await expect(page.getByRole('radio', { name: 'Conversation' })).toBeChecked()

  // Escape does the same (with nothing else to take it).
  await enter()
  await page.locator('body').click({ position: { x: 5, y: 790 } }) // the focus on no field
  await page.keyboard.press('Escape')
  await expect(page).toHaveURL(/\/s\/web-app$/)
  await expect(page.getByRole('radio', { name: 'Conversation' })).toBeChecked()

  // Opened directly: the list.
  const direct = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage()
  await direct.goto(`${DEMO}#/settings/voice`)
  await direct.getByRole('button', { name: 'Close settings' }).click()
  await expect(direct).toHaveURL(/#\/$/)
  await expect(direct.locator('section[aria-label="Sessions"]')).toBeVisible()
})
