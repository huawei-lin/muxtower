import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

// How this device reaches each daemon (Settings › This device) on the demo's daemons, one for each badge (`?paths`), at
// a phone's width (touch) and a desktop's: badges, a public path open with its hops, turning Funnel off, nothing past
// the window's edge (the words of each case are `features/connections`' own tests').

/** Every visible element of the list whose right edge passes the window's, and how far the page is too wide. */
const pastTheEdge = (page: Page) =>
  page.evaluate(() => {
    const over = [...document.querySelectorAll('[data-setting="device.connections"] *')]
      .filter((el) => el.getClientRects().length > 0 && el.getBoundingClientRect().right > innerWidth + 0.5)
      .map((el) => `${el.tagName.toLowerCase()} ${el.textContent?.slice(0, 40)}`)
    const wide = document.scrollingElement!.scrollWidth - innerWidth
    return wide > 0 ? [`the page, by ${wide} px`, ...over] : over
  })

const row = (page: Page, name: string) => page.locator(`[data-connection="${name}"]`)
const open = (width: number, touch: boolean) => ({ viewport: { width, height: 844 }, hasTouch: touch, isMobile: touch })

const VERDICTS = {
  'build-box': 'public',
  'acme-vps': 'public',
  nas: 'private',
  'this-laptop': 'private',
  'desk-mini': 'unencrypted',
  'acme-proxy': 'unknown',
  'old-box': 'unknown',
}

for (const [width, touch] of [
  [320, true],
  [368, true],
  [1280, false],
] as const) {
  test(`${touch ? 'touch' : 'mouse'} ${width}: every badge, the public paths open with hops and steps, all inside the window`, async ({
    browser,
  }) => {
    const page = await openDemo(browser, '?paths#/settings/device', open(width, touch))
    for (const [name, verdict] of Object.entries(VERDICTS)) await expect(row(page, name)).toHaveAttribute('data-verdict', verdict)
    await expect(row(page, 'spare-box')).toContainText('Unreachable')
    await expect(row(page, 'new-box')).toContainText('Not paired')
    await expect(row(page, 'laptop')).toContainText('Through build-box')
    await expect(page.getByRole('list', { name: 'Path to build-box' }).getByRole('listitem')).toHaveCount(3)
    await row(page, 'build-box').getByRole('button', { name: 'How to turn it off' }).click()
    await expect(page.getByText('In Cloudflare, remove the public hostname')).toBeVisible()
    await row(page, 'desk-mini').getByRole('button').click()
    await expect(page.getByRole('list', { name: 'Path to desk-mini' })).toBeVisible()
    await expect.poll(() => pastTheEdge(page)).toEqual([])
  })
}

for (const [knob, touch, said] of [
  ['paths', true, 'Off: the internet no longer reaches it'],
  ['paths=lost', false, 'No answer: this device may have lost this path.'],
] as const) {
  test(`turning Funnel off (?${knob}) asks first, then says what is known`, async ({ browser }) => {
    const page = await openDemo(browser, `?${knob}#/settings/device`, open(touch ? 368 : 1280, touch))
    const vps = row(page, 'acme-vps')
    await vps.getByRole('button', { name: 'Turn public exposure off' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog).toContainText('this address keeps working on your tailnet')
    await dialog.getByRole('button', { name: /^Turn off/ }).click()
    await expect(vps.getByRole('button', { name: 'Turning off…' })).toBeDisabled()
    await expect(vps).toContainText(said)
    await expect.poll(() => pastTheEdge(page)).toEqual([])
  })
}
