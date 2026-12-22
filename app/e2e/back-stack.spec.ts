import { expect, test, type Locator, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

// The system Back (Android's back button and gesture, the browser's Back, iOS's swipe) closes the top-most
// overlay first, keeping the page under it and its scroll; the next Back navigates as usual. The stack's rules
// are vitest's (components/ui/back-stack.test.ts); here, a real browser's history with the app's own router.
test.use({ viewport: { width: 368, height: 800 }, isMobile: true, hasTouch: true, reducedMotion: 'reduce' })

const SESSION = /#\/d\/demo\/s\/web-app$/
const LIST = /#\/(\?.*)?$/

/** The list, then web-app's conversation opened from it (so Back has a page to go back to). */
async function openConversation(page: Page) {
  await openDemo(page, '#/')
  await page.locator('a[href$="/s/web-app"]').first().click()
  await expect(page).toHaveURL(SESSION)
  await routeDrawn(page.getByRole('radio', { name: /^Conversation/ }))
  await page.getByRole('radio', { name: /^Conversation/ }).click()
  await expect(page.getByRole('img', { name: 'billing-vat.png' })).toBeVisible()
}

/** The scrolling column the picture sits in. */
const scrollerOf = (el: Locator) =>
  el.evaluateHandle((node) => {
    let at: HTMLElement | null = node.parentElement
    while (at && !(at.scrollHeight > at.clientHeight && /auto|scroll/.test(getComputedStyle(at).overflowY))) at = at.parentElement
    return at!
  })

/** The picture shown large: its stage inside the viewer. */
const preview = (page: Page) => page.getByTestId('image-stage')

test('Back closes the image preview, keeping the session and its scroll; the next Back leaves the session', async ({ page }) => {
  await openConversation(page)
  const thumb = page.getByRole('img', { name: 'billing-vat.png' })
  const scroller = await scrollerOf(thumb)
  // Scrolled a little off where it opened, so a reset would show.
  await scroller.evaluate((el: HTMLElement) => el.scrollBy(0, -40))
  await thumb.scrollIntoViewIfNeeded()
  const before = await scroller.evaluate((el: HTMLElement) => el.scrollTop)
  await thumb.click()
  await expect(preview(page)).toBeVisible()

  await page.goBack()
  await expect(preview(page)).toHaveCount(0)
  await expect(page).toHaveURL(SESSION)
  await expect(page.getByRole('img', { name: 'billing-vat.png' })).toBeVisible()
  expect(await scroller.evaluate((el: HTMLElement) => el.scrollTop)).toBe(before)

  await page.goBack()
  await expect(page).toHaveURL(LIST)
})

test('closed by its X, the preview leaves no entry behind: the next Back leaves the session at once', async ({ page }) => {
  await openConversation(page)
  await page.getByRole('img', { name: 'billing-vat.png' }).click()
  await expect(preview(page)).toBeVisible()
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await expect(preview(page)).toHaveCount(0)
  await expect.poll(() => page.evaluate(() => (history.state as Record<string, unknown> | null)?.muxtowerLayer ?? 0)).toBe(0)

  await page.goBack()
  await expect(page).toHaveURL(LIST)
})

test('a dialog (Session details): Back closes it, the session stays; the next Back leaves', async ({ page }) => {
  await openConversation(page)
  await page.getByRole('button', { name: 'Session details' }).click()
  const details = page.getByRole('dialog', { name: 'Session details' })
  await expect(details).toBeVisible()
  await page.goBack()
  await expect(details).toHaveCount(0)
  await expect(page).toHaveURL(SESSION)
  await expect(page.getByRole('img', { name: 'billing-vat.png' })).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(LIST)
})

test('nested dialogs (Session details, then Context & usage from it) unwind one per Back', async ({ page }) => {
  await openConversation(page)
  await page.getByRole('button', { name: 'Session details' }).click()
  const details = page.getByRole('dialog', { name: 'Session details' })
  await details.getByRole('button', { name: /Context & usage/ }).click()
  // Radix hides the dialog under the top one from the accessibility tree: counted by role attribute.
  const dialogs = page.locator('[role="dialog"]:not([data-drawer])')
  await expect(dialogs).toHaveCount(2)

  await page.goBack()
  await expect(dialogs).toHaveCount(1)
  await expect(details).toBeVisible()
  await page.goBack()
  await expect(dialogs).toHaveCount(0)
  await expect(page).toHaveURL(SESSION)
  await page.goBack()
  await expect(page).toHaveURL(LIST)
})

test('a dialog opened from the sessions drawer: Back closes the dialog, then the drawer, then leaves', async ({ page }) => {
  await openConversation(page)
  await page.getByRole('button', { name: /^Show sessions/ }).click()
  const drawer = page.locator('[data-drawer][aria-label="Sessions"]') // shut, it is inert: out of the tree
  await expect(drawer).toHaveAttribute('aria-modal', 'true')
  await drawer.getByRole('button', { name: 'New session', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: /New session/ })
  await expect(dialog).toBeVisible()

  await page.goBack()
  await expect(dialog).toHaveCount(0)
  await expect(drawer).toHaveAttribute('aria-modal', 'true') // the drawer stays open under it
  await page.goBack()
  await expect(drawer).not.toHaveAttribute('aria-modal', 'true')
  await expect(page).toHaveURL(SESSION)
  await page.goBack()
  await expect(page).toHaveURL(LIST)
})

test('the side chat: Back closes it, the session stays', async ({ page }) => {
  await openDemo(page, '#/')
  await page.locator('a[href$="/s/docs"]').first().click()
  const docs = /#\/d\/demo\/s\/docs$/
  await expect(page).toHaveURL(docs)
  await routeDrawn(page.getByRole('button', { name: 'Open side chat' }))
  await page.getByRole('button', { name: 'Open side chat' }).click()
  const panel = page.getByRole('dialog', { name: 'Side chat' })
  await expect(panel).toBeVisible()
  await page.goBack()
  await expect(panel).toHaveCount(0)
  await expect(page).toHaveURL(docs)
  await page.goBack()
  await expect(page).toHaveURL(LIST)
})

test('a menu shown as a sheet: Back closes it, the session stays; an item opening a dialog hands its entry on', async ({ page }) => {
  await openConversation(page)
  const more = page.getByRole('button', { name: 'More actions' })
  await more.click()
  const sheet = page.locator('[role="menu"][data-sheet]')
  await expect(sheet).toBeVisible()
  await page.goBack()
  await expect(sheet).toHaveCount(0)
  await expect(page).toHaveURL(SESSION)
  await expect(page.getByRole('img', { name: 'billing-vat.png' })).toBeVisible()

  // Again, and an item that opens a dialog: the menu's entry is the dialog's now, so one Back closes the dialog
  // and the next leaves the session (nothing stale between them).
  const entries = () => page.evaluate(() => history.length)
  const before = await entries()
  await more.click()
  await sheet.getByRole('menuitem', { name: /^Rename/ }).click()
  const rename = page.getByRole('dialog', { name: /Rename/ })
  await expect(rename).toBeVisible()
  // One entry, the menu's handed to the dialog: a push of its own (beside the menu's) would show as two, at once.
  expect(await entries()).toBe(before + 1)
  await page.goBack()
  await expect(rename).toHaveCount(0)
  await expect(page).toHaveURL(SESSION)
  await page.goBack()
  await expect(page).toHaveURL(LIST)
})
