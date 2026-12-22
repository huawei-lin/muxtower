import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

// A security incident on the demo's Todo list (`?security=all`: open, ended, and one on the joined computer) and
// the security history it links to, laid out in a real browser at a phone's width (touch) and a desktop's: the
// row's addresses wrap inside it, the history's lines open in place, nothing overflows sideways (jsdom sees no
// layout: the rows' words are `security-row.test.tsx`'s, the history's `security-history.test.tsx`'s).

/** How far the page is wider than its window (px); 0 or less: nothing overflows. */
const overflow = (page: Page) => page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)

/** Every visible element inside `selector` whose right edge passes the window's. */
const pastTheEdge = (page: Page, selector: string) =>
  page
    .locator(selector)
    .evaluateAll((roots) =>
      roots.flatMap((root) =>
        [root, ...root.querySelectorAll('*')]
          .filter((el) => el.getClientRects().length > 0 && el.getBoundingClientRect().right > innerWidth + 0.5)
          .map((el) => `${el.tagName.toLowerCase()} ${el.textContent?.slice(0, 40)}`),
      ),
    )

for (const [width, touch] of [
  [368, true],
  [1280, false],
] as const) {
  const kind = touch ? 'touch' : 'mouse'
  test(`${kind} ${width}: the Todo list's security rows (open, ended, a joined computer's) fit; History opens the incident`, async ({
    browser,
  }) => {
    const page = await openDemo(browser, '?security=all#/inbox', { viewport: { width, height: 844 }, hasTouch: touch, isMobile: touch })
    const open = page.locator('li[data-security="open"]').first()
    await expect(open).toContainText('132 failed sign-ins in the last hour from 3 addresses')
    await expect(open).toContainText('1,204 in all')
    await expect(page.locator('li[data-security="ended"]')).toContainText('Ended: 48 failed sign-ins from 1 address')
    await expect(page.getByRole('listitem', { name: /^Security incident/ }).filter({ hasText: 'On laptop' })).toContainText(
      'Its history is kept on laptop.',
    )
    // The security rows come first, before any other item.
    await expect(page.locator('li[data-item]').first()).toHaveAttribute('data-security', 'open')
    await expect.poll(() => overflow(page), { message: 'the page is wider than the window by (px)' }).toBeLessThanOrEqual(0)
    expect(await pastTheEdge(page, 'li[data-security]')).toEqual([])

    await open.getByRole('link', { name: 'History' }).click()
    await expect(page).toHaveURL(/#\/settings\/security\/history\?incident=7$/)
    const line = page.getByRole('button', { name: /· 1,204 failed sign-ins · 3 addresses$/ })
    await expect(line).toHaveAttribute('aria-expanded', 'true')
    await expect(page.getByRole('button', { name: 'Copy 203.0.113.57' })).toBeVisible()
    await expect(page.getByText('Open', { exact: true })).toBeVisible()
  })

  test(`${kind} ${width}: the security history by day, a line opening in place, older pages, events as text`, async ({ browser }) => {
    const page = await openDemo(browser, '#/settings/security/history', {
      viewport: { width, height: 844 },
      hasTouch: touch,
      isMobile: touch,
    })
    const yesterday = page.getByRole('button', { name: /· 48 failed sign-ins · 1 address$/ })
    await expect(yesterday).toHaveAttribute('aria-expanded', 'false')
    await yesterday.click()
    await expect(yesterday).toHaveAttribute('aria-expanded', 'true')
    await expect(page.getByRole('button', { name: 'Copy 198.51.100.23' })).toBeVisible()
    await page.getByRole('button', { name: 'Show older incidents' }).click()
    const pairing = page.getByRole('button', { name: /· 17 failed sign-ins · 2 addresses$/ })
    await pairing.click()
    await expect(page.getByText('2001:db8:4f2a:10::/64 × 11')).toBeVisible()
    await expect(page.getByRole('region', { name: 'Pairing and devices' })).toContainText('Pair request allowed')
    await expect.poll(() => overflow(page), { message: 'the page is wider than the window by (px)' }).toBeLessThanOrEqual(0)
    expect(await pastTheEdge(page, '[aria-labelledby="security-incidents"], [aria-labelledby="security-events"]')).toEqual([])
  })
}

// The narrowest phone: the Todo row and the history, the big incident opened (64 addresses), inside the window.
test('touch 320: the security row and the opened history stay inside the window', async ({ browser }) => {
  const context = { viewport: { width: 320, height: 700 }, hasTouch: true, isMobile: true }
  const page = await openDemo(browser, '?security=all#/inbox', context)
  await expect(page.locator('li[data-security="open"]').first()).toBeVisible()
  await expect.poll(() => overflow(page), { message: 'the page is wider than the window by (px)' }).toBeLessThanOrEqual(0)
  expect(await pastTheEdge(page, 'li[data-security]')).toEqual([])
  await openDemo(page, '#/settings/security/history?incident=7')
  await expect(page.getByRole('button', { name: /· 1,204 failed sign-ins · 3 addresses$/ })).toHaveAttribute('aria-expanded', 'true')
  await page.getByRole('button', { name: 'Show older incidents' }).click()
  await page.getByRole('button', { name: /· 25,310 failed sign-ins · 4,096\+ addresses$/ }).click()
  await expect(page.getByText('Addresses: over 4,096, the first 64 kept')).toBeVisible()
  await expect.poll(() => overflow(page), { message: 'the page is wider than the window by (px)' }).toBeLessThanOrEqual(0)
  expect(await pastTheEdge(page, '[aria-labelledby="security-incidents"], [aria-labelledby="security-events"]')).toEqual([])
})
